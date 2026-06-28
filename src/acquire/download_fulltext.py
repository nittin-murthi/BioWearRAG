"""
Step 1.3: Download Open Access full text PDFs

Uses Unpaywall API to find and download OA PDFs for papers in the metadata.
Only downloads papers marked as OA and with valid DOIs.

Features:
- Checkpoint/resume: Saves progress to data/pdfs/.download_checkpoint.json
- Graceful shutdown: Signal handlers (SIGINT/SIGTERM) save checkpoint on interrupt
- Atomic writes: Checkpoint and metadata files use temp files then rename
- Automatic resume: Restarts from last checkpoint if interrupted
- Error recovery: Saves checkpoint on errors to avoid data loss

Requirements:
- Unpaywall API email (free tier: 100,000 requests/day)
- Set UNPAYWALL_EMAIL environment variable or edit config

Output:
- PDFs saved to data/pdfs/{paper_id}.pdf
- Metadata updated with fulltext_url
- Checkpoint file: data/pdfs/.download_checkpoint.json
"""

import json
import sys
import time
import logging
import signal
from pathlib import Path
from typing import Dict, List, Optional, Set
from datetime import datetime
import pandas as pd
import requests
from tqdm import tqdm
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Setup logging (default to DEBUG for detailed output)
LOG_LEVEL = os.getenv("LOG_LEVEL", "DEBUG").upper()
log_level = getattr(logging, LOG_LEVEL, logging.DEBUG)
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)
logger.setLevel(log_level)  # Ensure logger level is set
logger.debug(f"Logging level set to: {logging.getLevelName(log_level)}")

# Configuration
UNPAYWALL_BASE_URL = "https://api.unpaywall.org/v2"
UNPAYWALL_EMAIL = os.getenv("UNPAYWALL_EMAIL", os.getenv("NCBI_EMAIL", ""))
RATE_LIMIT_DELAY = 0.2  # 200ms delay between requests (conservative, 5 req/sec max)
MDPI_RATE_LIMIT_DELAY = 1.5  # 1.5s delay for MDPI (more conservative to avoid rate limiting)

# Checkpoint file
CHECKPOINT_FILE = Path(__file__).parent.parent.parent / "data" / "pdfs" / ".download_checkpoint.json"


class PDFDownloader:
    """Download OA PDFs using Unpaywall API"""
    
    def __init__(self, metadata_dir: Path, pdf_dir: Path, email: str):
        self.metadata_dir = metadata_dir
        self.pdf_dir = pdf_dir
        self.email = email
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.should_save_checkpoint = True
        
        # Load checkpoint
        self.downloaded_papers: Set[str] = set()
        self.failed_papers: Set[str] = set()
        self.load_checkpoint()
        
        if not email:
            raise ValueError(
                "UNPAYWALL_EMAIL not set. Set it in .env file or environment variable.\n"
                "Free tier: 100,000 requests/day. Email required for API access."
            )
        
        # Setup signal handlers for graceful shutdown (cross-platform)
        if hasattr(signal, 'SIGINT'):
            signal.signal(signal.SIGINT, self._signal_handler)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, self._signal_handler)
    
    def _signal_handler(self, signum, frame):
        """Handle interrupt signals gracefully"""
        logger.info(f"\nReceived signal {signum}. Saving checkpoint and exiting gracefully...")
        self.save_checkpoint()
        logger.info("Checkpoint saved. You can resume by running the script again.")
        sys.exit(0)
    
    def load_checkpoint(self):
        """Load download progress from checkpoint"""
        logger.debug(f"Checking for checkpoint file: {CHECKPOINT_FILE}")
        if CHECKPOINT_FILE.exists():
            try:
                logger.debug(f"Checkpoint file exists, loading...")
                with open(CHECKPOINT_FILE, 'r') as f:
                    checkpoint = json.load(f)
                    self.downloaded_papers = set(checkpoint.get("downloaded", []))
                    self.failed_papers = set(checkpoint.get("failed", []))
                logger.info(f"Loaded checkpoint: {len(self.downloaded_papers)} downloaded, {len(self.failed_papers)} failed")
                logger.debug(f"Checkpoint loaded from: {checkpoint.get('updated_at', 'unknown time')}")
                if self.downloaded_papers:
                    logger.debug(f"Sample downloaded paper IDs: {list(self.downloaded_papers)[:3]}")
                if self.failed_papers:
                    logger.debug(f"Sample failed paper IDs: {list(self.failed_papers)[:3]}")
            except Exception as e:
                logger.warning(f"Error loading checkpoint: {e}", exc_info=True)
        else:
            logger.debug("No checkpoint file found, starting fresh")
    
    def save_checkpoint(self):
        """Save download progress to checkpoint (atomic write)"""
        if not self.should_save_checkpoint:
            return
        
        try:
            checkpoint = {
                "downloaded": list(self.downloaded_papers),
                "failed": list(self.failed_papers),
                "updated_at": datetime.now().isoformat()
            }
            CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
            
            # Atomic write: save to temp file first, then rename
            temp_file = CHECKPOINT_FILE.with_suffix('.tmp')
            with open(temp_file, 'w', encoding='utf-8') as f:
                json.dump(checkpoint, f, indent=2, ensure_ascii=False)
            temp_file.replace(CHECKPOINT_FILE)
            
            logger.debug(f"Checkpoint saved to {CHECKPOINT_FILE}")
        except Exception as e:
            logger.error(f"Failed to save checkpoint: {e}")
    
    def get_oa_url(self, doi: str) -> Optional[str]:
        """
        Query Unpaywall API to get best OA PDF URL.
        Returns None if no OA PDF available.
        """
        if not doi:
            logger.debug("get_oa_url called with empty DOI")
            return None
        
        # Clean DOI
        original_doi = doi
        doi = doi.strip()
        if doi.startswith("http://") or doi.startswith("https://"):
            doi = doi.split("doi.org/")[-1] if "doi.org/" in doi else doi
        
        logger.debug(f"Querying Unpaywall API for DOI: {doi} (original: {original_doi})")
        url = f"{UNPAYWALL_BASE_URL}/{doi}?email={self.email}"
        logger.debug(f"Unpaywall API URL: {url}")
        
        try:
            logger.debug(f"Sending GET request to Unpaywall API...")
            start_time = time.time()
            response = requests.get(url, timeout=10)
            elapsed = time.time() - start_time
            logger.debug(f"Unpaywall API response received in {elapsed:.2f}s - Status: {response.status_code}")
            
            response.raise_for_status()
            data = response.json()
            logger.debug(f"Unpaywall API response keys: {list(data.keys())}")
            
            # Check for best OA location
            best_location = data.get("best_oa_location")
            logger.debug(f"best_oa_location: {best_location is not None}")
            if best_location:
                pdf_url = best_location.get("url_for_pdf")
                license_info = best_location.get("license", "")
                host_type = best_location.get("host_type", "")
                logger.debug(f"Best OA location - PDF URL: {pdf_url}, License: {license_info}, Host: {host_type}")
                if pdf_url:
                    logger.info(f"✓ Found OA PDF for {doi}: {pdf_url[:80]}... (license: {license_info}, host: {host_type})")
                    return pdf_url
            
            # Check other OA locations as fallback
            oa_locations = data.get("oa_locations", [])
            logger.debug(f"Checking {len(oa_locations)} alternative OA locations")
            for idx, location in enumerate(oa_locations):
                pdf_url = location.get("url_for_pdf")
                if pdf_url:
                    logger.debug(f"Found OA PDF (fallback #{idx+1}): {pdf_url[:80]}...")
                    logger.info(f"✓ Found OA PDF (fallback) for {doi}: {pdf_url[:80]}...")
                    return pdf_url
            
            is_oa = data.get("is_oa", False)
            logger.debug(f"No OA PDF found for {doi} (is_oa: {is_oa})")
            logger.info(f"✗ No OA PDF available for {doi}")
            return None
            
        except requests.exceptions.Timeout as e:
            logger.warning(f"Timeout querying Unpaywall for {doi}: {e}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.warning(f"HTTP error querying Unpaywall for {doi}: {e} (status: {response.status_code if 'response' in locals() else 'unknown'})")
            return None
        except requests.exceptions.RequestException as e:
            logger.warning(f"Request error querying Unpaywall for {doi}: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.warning(f"Invalid JSON response for {doi}: {e}")
            if 'response' in locals():
                logger.debug(f"Response text (first 200 chars): {response.text[:200]}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error querying Unpaywall for {doi}: {e}", exc_info=True)
            return None
    
    def download_pdf(self, pdf_url: str, paper_id: str, doi: Optional[str] = None) -> bool:
        """Download PDF from URL and save to pdf_dir"""
        pdf_path = self.pdf_dir / f"{paper_id}.pdf"
        
        # Skip if already downloaded
        if pdf_path.exists():
            file_size = pdf_path.stat().st_size
            logger.debug(f"PDF already exists: {pdf_path} ({file_size} bytes)")
            return True
        
        logger.debug(f"Starting PDF download for {paper_id}")
        logger.debug(f"PDF URL: {pdf_url}")
        logger.debug(f"Target path: {pdf_path}")
        
        try:
            from urllib.parse import urlparse, urljoin
            import re
            session = requests.Session()
            parsed_url = urlparse(pdf_url)
            
            # MDPI-specific handling: robots.txt allows PDFs, but need proper headers
            if 'mdpi.com' in parsed_url.netloc:
                # Extract article URL from PDF URL for proper Referer
                # PDF URL: https://www.mdpi.com/2079-9292/12/3/456/pdf
                # Article URL: https://www.mdpi.com/2079-9292/12/3/456
                article_url = pdf_url.replace('/pdf', '').replace('/pdf?version=', '').split('?')[0]
                
                # Visit article page first to establish session and get proper Referer context
                logger.debug(f"MDPI: Visiting article page first: {article_url}")
                try:
                    article_headers = {
                        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                        'Accept-Language': 'en-US,en;q=0.9',
                        'Accept-Encoding': 'gzip, deflate, br',
                        'Connection': 'keep-alive',
                    }
                    session.get(article_url, timeout=10, headers=article_headers, allow_redirects=True)
                    logger.debug(f"MDPI: Article page visited, session established")
                    time.sleep(0.5)  # Small delay between article page and PDF request
                except Exception as e:
                    logger.debug(f"MDPI: Failed to visit article page: {e} (continuing anyway)")
                
                # Use article URL as Referer (critical for MDPI)
                referer = article_url
            else:
                # For other publishers, use domain root as Referer
                referer = f"{parsed_url.scheme}://{parsed_url.netloc}/"
            
            # Browser-like headers (critical for avoiding 403)
            headers = {
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Accept': 'application/pdf,text/html;q=0.9,*/*;q=0.8',  # MDPI-specific: prefer PDF but accept HTML
                'Accept-Language': 'en-US,en;q=0.9',
                'Accept-Encoding': 'gzip, deflate, br',
                'Connection': 'keep-alive',
                'Referer': referer,  # Critical: point to article page, not just domain
                'Upgrade-Insecure-Requests': '1',
            }
            
            logger.debug(f"Downloading PDF with browser-like headers (Referer: {referer[:60]}...)")
            start_time = time.time()
            response = session.get(pdf_url, timeout=30, allow_redirects=True, stream=True, headers=headers)
            elapsed = time.time() - start_time
            logger.debug(f"PDF request completed in {elapsed:.2f}s - Status: {response.status_code}")
            
            response.raise_for_status()
            
            # Strategy 3: Better redirect handling - check content type BEFORE saving
            content_type = response.headers.get("content-type", "").lower()
            content_length = response.headers.get("content-length", "unknown")
            logger.debug(f"Response headers - Content-Type: {content_type}, Content-Length: {content_length}")
            
            # Strategy 3: If we got HTML instead of PDF, try to find PDF link (especially for PMC)
            if "text/html" in content_type:
                logger.debug(f"Strategy 3: Got HTML instead of PDF, checking for redirect or PDF link...")
                # Read a bit of the response to check if it's a redirect page
                peek_content = b""
                for chunk in response.iter_content(chunk_size=1024):
                    peek_content += chunk
                    if len(peek_content) > 5000:  # Read first 5KB
                        break
                response.close()  # Close the stream
                
                # Strategy 3a: For PMC, try alternative URL pattern
                if 'pmc.ncbi.nlm.nih.gov' in pdf_url:
                    pmc_id = pdf_url.split('/articles/')[1].split('/')[0] if '/articles/' in pdf_url else None
                    if pmc_id:
                        # Try PMC's direct PDF URL format
                        alternative_url = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/pdf/"
                        logger.debug(f"Strategy 3a: Trying alternative PMC URL: {alternative_url}")
                        try:
                            alt_response = session.get(alternative_url, timeout=30, allow_redirects=True, stream=True, headers=headers)
                            if alt_response.status_code == 200:
                                alt_content_type = alt_response.headers.get("content-type", "").lower()
                                logger.debug(f"Strategy 3a: Alternative URL - Status: {alt_response.status_code}, Content-Type: {alt_content_type}")
                                if "application/pdf" in alt_content_type:
                                    logger.debug(f"Strategy 3a: Alternative URL works, using it")
                                    response = alt_response
                                    content_type = alt_content_type
                                else:
                                    alt_response.close()
                        except Exception as e:
                            logger.debug(f"Strategy 3a: Alternative URL failed: {e}")
                
                # Strategy 3b: Try to extract PDF URL from HTML
                if "text/html" in content_type:
                    import re
                    pdf_links = re.findall(rb'href=["\']([^"\']*\.pdf[^"\']*)["\']', peek_content, re.IGNORECASE)
                    if pdf_links:
                        new_pdf_url = pdf_links[0].decode('utf-8', errors='ignore')
                        if not new_pdf_url.startswith('http'):
                            new_pdf_url = urljoin(pdf_url, new_pdf_url)
                        logger.debug(f"Strategy 3b: Found PDF link in HTML: {new_pdf_url[:80]}...")
                        # Retry with new URL
                        response = session.get(new_pdf_url, timeout=30, allow_redirects=True, stream=True, headers=headers)
                        content_type = response.headers.get("content-type", "").lower()
                        logger.debug(f"Strategy 3b: Retry - Content-Type: {content_type}")
                    else:
                        logger.warning(f"Strategy 3: HTML response but no PDF link found, aborting")
                        return False
            
            if "pdf" not in content_type and not pdf_url.endswith(".pdf"):
                logger.warning(f"Unexpected content type for {pdf_url}: {content_type} (continuing anyway)")
                # Continue anyway, some servers don't set content-type correctly
            
            # Save PDF
            logger.debug(f"Writing PDF to {pdf_path}...")
            bytes_written = 0
            chunk_count = 0
            with open(pdf_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:  # filter out keep-alive new chunks
                        f.write(chunk)
                        bytes_written += len(chunk)
                        chunk_count += 1
                        if chunk_count % 100 == 0:
                            logger.debug(f"  Downloaded {bytes_written:,} bytes ({chunk_count} chunks)")
            
            file_size = pdf_path.stat().st_size
            logger.debug(f"PDF download complete: {file_size:,} bytes written in {chunk_count} chunks")
            
            # Verify file is not empty and looks like PDF
            if file_size < 1000:  # Too small to be a real PDF
                pdf_path.unlink()
                logger.warning(f"Downloaded file too small ({file_size} bytes), removed: {pdf_path}")
                return False
            
            # Check PDF magic bytes
            logger.debug(f"Verifying PDF magic bytes...")
            with open(pdf_path, 'rb') as f:
                header = f.read(4)
                logger.debug(f"File header (hex): {header.hex()}, (ascii): {header}")
                if header != b'%PDF':
                    pdf_path.unlink()
                    logger.warning(f"File is not a valid PDF (header: {header}), removed: {pdf_path}")
                    return False
            
            logger.info(f"✓ Successfully downloaded PDF: {pdf_path.name} ({file_size:,} bytes)")
            return True
            
        except requests.exceptions.Timeout as e:
            logger.warning(f"Timeout downloading PDF from {pdf_url}: {e}")
            if pdf_path.exists():
                pdf_path.unlink()
                logger.debug(f"Removed incomplete file: {pdf_path}")
            return False
        except requests.exceptions.HTTPError as e:
            logger.warning(f"HTTP error downloading PDF from {pdf_url}: {e} (status: {response.status_code if 'response' in locals() else 'unknown'})")
            if pdf_path.exists():
                pdf_path.unlink()
                logger.debug(f"Removed incomplete file: {pdf_path}")
            return False
        except requests.exceptions.RequestException as e:
            logger.warning(f"Request error downloading PDF from {pdf_url}: {e}")
            if pdf_path.exists():
                pdf_path.unlink()
                logger.debug(f"Removed incomplete file: {pdf_path}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error downloading PDF: {e}", exc_info=True)
            if pdf_path.exists():
                pdf_path.unlink()
                logger.debug(f"Removed incomplete file: {pdf_path}")
            return False
    
    def process_paper(self, paper: Dict) -> Optional[str]:
        """
        Process a single paper: get OA URL and download PDF.
        Returns fulltext_url if successful, None otherwise.
        """
        paper_id = paper.get("paper_id", "")
        doi = paper.get("doi", "").strip()
        oa_status = paper.get("oa_status", "closed")
        title = paper.get("title", "")[:60]  # For logging
        
        logger.debug(f"Processing paper: {paper_id}")
        logger.debug(f"  Title: {title}...")
        logger.debug(f"  DOI: {doi}")
        logger.debug(f"  OA Status: {oa_status}")
        
        # Skip if already downloaded
        if paper_id in self.downloaded_papers:
            pdf_path = self.pdf_dir / f"{paper_id}.pdf"
            if pdf_path.exists():
                logger.debug(f"Paper {paper_id} already in downloaded set, checking file...")
                # Return existing URL (could be reconstructed or stored in metadata)
                file_url = f"file://{pdf_path.absolute()}"
                logger.debug(f"  File exists, returning: {file_url}")
                return file_url
            else:
                logger.debug(f"Paper {paper_id} in downloaded set but file missing, will re-download")
        
        # Skip if already failed
        if paper_id in self.failed_papers:
            logger.debug(f"Paper {paper_id} already in failed set, skipping")
            return None
        
        # Only process open access papers with DOI
        if oa_status != "open" or not doi:
            logger.debug(f"Skipping {paper_id}: oa_status={oa_status}, doi={bool(doi)}")
            return None
        
        # Get OA URL from Unpaywall
        logger.debug(f"Querying Unpaywall for DOI: {doi}")
        pdf_url = self.get_oa_url(doi)
        if not pdf_url:
            logger.debug(f"No OA URL found for {paper_id}, marking as failed")
            self.failed_papers.add(paper_id)
            return None
        
        logger.debug(f"OA URL found: {pdf_url[:80]}...")
        
        # Download PDF
        logger.debug(f"Downloading PDF for {paper_id}...")
        if self.download_pdf(pdf_url, paper_id, doi=doi):
            logger.debug(f"PDF download successful for {paper_id}, adding to downloaded set")
            self.downloaded_papers.add(paper_id)
            # Return the original URL (not file path) for metadata
            return pdf_url
        else:
            logger.debug(f"PDF download failed for {paper_id}, marking as failed")
            self.failed_papers.add(paper_id)
            return None
    
    def update_metadata(self, df: pd.DataFrame, results: Dict[str, str]) -> pd.DataFrame:
        """Update metadata DataFrame with fulltext_url"""
        df = df.copy()
        df["fulltext_url"] = df["paper_id"].map(results).fillna(df["fulltext_url"])
        return df
    
    def download_all(self, max_papers: Optional[int] = None) -> pd.DataFrame:
        """
        Download PDFs for all papers in metadata.
        
        Args:
            max_papers: Optional limit for testing (None = download all)
        
        Returns:
            Updated DataFrame with fulltext_url column
        """
        # Load metadata
        metadata_file = self.metadata_dir / "metadata_canonical.csv"
        if not metadata_file.exists():
            raise FileNotFoundError(f"Metadata file not found: {metadata_file}")
        
        logger.info(f"Loading metadata from {metadata_file}")
        logger.debug(f"Metadata file path: {metadata_file.absolute()}")
        df = pd.read_csv(metadata_file)
        logger.info(f"Loaded {len(df)} papers")
        logger.debug(f"Metadata columns: {list(df.columns)}")
        
        # Filter: only OA papers with DOI
        logger.debug("Filtering papers: oa_status == 'open' AND doi not null/empty")
        initial_count = len(df)
        df_to_process = df[
            (df["oa_status"] == "open") & 
            (df["doi"].notna()) & 
            (df["doi"] != "")
        ].copy()
        filtered_count = initial_count - len(df_to_process)
        logger.info(f"Papers to process: {len(df_to_process)} (OA + DOI)")
        logger.debug(f"Filtered out {filtered_count} papers (non-OA or missing DOI)")
        
        # Show breakdown
        oa_status_counts = df["oa_status"].value_counts()
        logger.debug(f"OA status breakdown: {oa_status_counts.to_dict()}")
        doi_counts = df["doi"].notna().sum()
        logger.debug(f"Papers with DOI: {doi_counts}/{len(df)} ({100*doi_counts/len(df):.1f}%)")
        
        if max_papers:
            original_count = len(df_to_process)
            df_to_process = df_to_process.head(max_papers)
            logger.info(f"Limited to {max_papers} papers for testing (from {original_count} available)")
            logger.debug(f"Processing first {len(df_to_process)} papers")
        
        # Process papers
        logger.info("=" * 80)
        logger.info("Starting PDF download process...")
        logger.info("=" * 80)
        logger.debug(f"PDF directory: {self.pdf_dir.absolute()}")
        logger.debug(f"Checkpoint file: {CHECKPOINT_FILE.absolute()}")
        logger.debug(f"Rate limit delay: {RATE_LIMIT_DELAY}s between requests")
        
        results = {}
        failed_count = 0
        skipped_count = 0
        failed_papers_details = []  # Track failed papers with details for manual download
        
        try:
            for idx, paper in tqdm(df_to_process.iterrows(), total=len(df_to_process), desc="Downloading PDFs"):
                paper_dict = paper.to_dict()
                paper_id = paper_dict["paper_id"]
                
                try:
                    paper_num = len(results) + failed_count + skipped_count + 1
                    logger.debug(f"\n--- Processing paper {paper_num}/{len(df_to_process)} ---")
                    
                    # Skip if already downloaded
                    if paper_id in self.downloaded_papers:
                        pdf_path = self.pdf_dir / f"{paper_id}.pdf"
                        if pdf_path.exists():
                            logger.debug(f"Paper {paper_id} already downloaded, skipping")
                            # Keep existing URL or reconstruct
                            existing_url = paper_dict.get("fulltext_url", "")
                            if not existing_url:
                                results[paper_id] = f"file://{pdf_path.absolute()}"
                            else:
                                results[paper_id] = existing_url
                            skipped_count += 1
                            logger.debug(f"Skipped (already downloaded): {skipped_count}")
                            continue
                    
                    # Check if already failed (from previous run) - include in report
                    if paper_id in self.failed_papers:
                        logger.debug(f"Paper {paper_id} already in failed set, adding to report")
                        failed_papers_details.append({
                            "paper_id": paper_id,
                            "title": paper_dict.get("title", "")[:100],
                            "doi": paper_dict.get("doi", ""),
                            "pmid": paper_dict.get("pmid", ""),
                            "pmcid": paper_dict.get("pmcid", ""),
                            "year": paper_dict.get("year", ""),
                            "authors": paper_dict.get("authors", "")[:80],
                        })
                        failed_count += 1
                        skipped_count += 1
                        continue
                    
                    # Process paper
                    logger.debug(f"Processing paper {paper_num}: {paper_id}")
                    fulltext_url = self.process_paper(paper_dict)
                    if fulltext_url:
                        results[paper_id] = fulltext_url
                        logger.info(f"[{paper_num}/{len(df_to_process)}] ✓ Success: {paper_id}")
                    else:
                        failed_count += 1
                        # Track failed paper details for manual download report
                        failed_papers_details.append({
                            "paper_id": paper_id,
                            "title": paper_dict.get("title", "")[:100],  # First 100 chars
                            "doi": paper_dict.get("doi", ""),
                            "pmid": paper_dict.get("pmid", ""),
                            "pmcid": paper_dict.get("pmcid", ""),
                            "year": paper_dict.get("year", ""),
                            "authors": paper_dict.get("authors", "")[:80],  # First 80 chars
                        })
                        logger.info(f"[{paper_num}/{len(df_to_process)}] ✗ Failed: {paper_id}")
                    
                    # Rate limiting (longer delay for MDPI to avoid 403s)
                    # Check if paper is from MDPI based on DOI (10.3390 = MDPI)
                    doi = paper_dict.get("doi", "")
                    is_mdpi = str(doi).startswith("10.3390") if doi else False
                    delay = MDPI_RATE_LIMIT_DELAY if is_mdpi else RATE_LIMIT_DELAY
                    logger.debug(f"Rate limiting: sleeping {delay}s...")
                    time.sleep(delay)
                    
                    # Save checkpoint every 10 papers (more frequent for safety)
                    total_processed = len(results) + failed_count
                    if total_processed % 10 == 0:
                        logger.info(f"Progress checkpoint: {len(results)} downloaded, {failed_count} failed, {skipped_count} skipped - saving checkpoint...")
                        self.save_checkpoint()
                        logger.debug(f"Checkpoint saved successfully")
                        
                except KeyboardInterrupt:
                    logger.info("\nInterrupted during paper processing. Saving checkpoint...")
                    self.save_checkpoint()
                    raise
                except Exception as e:
                    logger.warning(f"Error processing paper {paper_id}: {e}")
                    # Mark as failed to avoid retrying immediately
                    self.failed_papers.add(paper_id)
                    failed_count += 1
                    # Save checkpoint on error
                    self.save_checkpoint()
                    continue
                    
        except KeyboardInterrupt:
            logger.info("\nInterrupted by user. Saving checkpoint...")
            self.save_checkpoint()
            raise
        
        # Final checkpoint save
        self.save_checkpoint()
        
        # Update metadata
        df_updated = self.update_metadata(df, results)
        
        # Save updated metadata (atomic write for CSV)
        output_csv = self.metadata_dir / "metadata_canonical.csv"
        output_jsonl = self.metadata_dir / "metadata_canonical.jsonl"
        
        # Atomic write for CSV
        temp_csv = output_csv.with_suffix('.tmp')
        df_updated.to_csv(temp_csv, index=False)
        temp_csv.replace(output_csv)
        
        # JSONL write (smaller file, less critical for atomic write)
        df_updated.to_json(output_jsonl, orient="records", lines=True)
        
        logger.info("=" * 80)
        logger.info("Download Summary")
        logger.info("=" * 80)
        logger.info(f"Total papers processed: {len(df_to_process)}")
        logger.info(f"Successfully downloaded: {len(results)}")
        logger.info(f"Already downloaded (skipped): {skipped_count}")
        logger.info(f"Failed/not available: {failed_count}")
        logger.info(f"Updated metadata saved to: {output_csv}")
        logger.info(f"Checkpoint file: {CHECKPOINT_FILE}")
        logger.info("=" * 80)
        
        # Save failed papers report for manual download
        if failed_papers_details:
            failed_report_csv = self.metadata_dir / "failed_downloads_manual.csv"
            failed_report_jsonl = self.metadata_dir / "failed_downloads_manual.jsonl"
            
            df_failed = pd.DataFrame(failed_papers_details)
            # Add manual download URLs
            df_failed["doi_url"] = df_failed["doi"].apply(lambda x: f"https://doi.org/{x}" if pd.notna(x) and x else "")
            df_failed["pmc_url"] = df_failed["pmcid"].apply(lambda x: f"https://www.ncbi.nlm.nih.gov/pmc/articles/{x}/" if pd.notna(x) and isinstance(x, str) and x.startswith("PMC") else "")
            
            # Reorder columns for readability
            column_order = ["paper_id", "title", "doi", "doi_url", "pmid", "pmcid", "pmc_url", "year", "authors"]
            df_failed = df_failed[[col for col in column_order if col in df_failed.columns]]
            
            df_failed.to_csv(failed_report_csv, index=False)
            df_failed.to_json(failed_report_jsonl, orient="records", lines=True)
            
            logger.info("=" * 80)
            logger.info(f"⚠ FAILED DOWNLOADS REPORT")
            logger.info("=" * 80)
            logger.info(f"Failed papers report saved to:")
            logger.info(f"  CSV: {failed_report_csv}")
            logger.info(f"  JSONL: {failed_report_jsonl}")
            logger.info(f"")
            logger.info(f"These {len(failed_papers_details)} papers need manual download.")
            logger.info(f"Use the DOI URLs or PMC URLs in the report to download manually.")
            logger.info("=" * 80)
        
        return df_updated


def main():
    """Main entry point"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Download OA PDFs using Unpaywall API")
    parser.add_argument(
        "--max-papers",
        type=int,
        default=None,
        help="Limit number of papers to download (for testing)"
    )
    parser.add_argument(
        "--email",
        type=str,
        default=None,
        help="Unpaywall API email (overrides env variable)"
    )
    args = parser.parse_args()
    
    # Set up paths
    project_root = Path(__file__).parent.parent.parent
    metadata_dir = project_root / "data" / "metadata"
    pdf_dir = project_root / "data" / "pdfs"
    
    # Get email
    email = args.email or UNPAYWALL_EMAIL
    if not email:
        logger.error(
            "UNPAYWALL_EMAIL not set. Set it in .env file, environment variable, or --email flag.\n"
            "Free tier: 100,000 requests/day. Email required for API access."
        )
        return 1
    
    try:
        downloader = PDFDownloader(metadata_dir, pdf_dir, email)
        df_updated = downloader.download_all(max_papers=args.max_papers)
        logger.info("PDF download completed successfully!")
        return 0
    except KeyboardInterrupt:
        logger.info("\nInterrupted by user. Checkpoint saved.")
        return 1
    except Exception as e:
        logger.error(f"Error during download: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())

