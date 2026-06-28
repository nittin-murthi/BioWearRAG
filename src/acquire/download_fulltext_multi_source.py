"""
Multi-source PDF download script for failed papers

Attempts to download PDFs from multiple sources:
1. Unpaywall (already tried, but retry with better handling)
2. Semantic Scholar API
3. Crossref (for metadata/links)
4. arXiv (for arXiv papers)
5. PMC direct (for papers with PMCID)

This script specifically targets papers from failed_downloads_manual.csv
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
from urllib.parse import urlparse
import pandas as pd

# Load environment variables
load_dotenv()

# Setup logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
log_level = getattr(logging, LOG_LEVEL, logging.INFO)
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
UNPAYWALL_BASE_URL = "https://api.unpaywall.org/v2"
UNPAYWALL_EMAIL = os.getenv("UNPAYWALL_EMAIL", os.getenv("NCBI_EMAIL", ""))
SEMANTIC_SCHOLAR_API_KEY = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")  # Optional but recommended
RATE_LIMIT_DELAY = 0.2  # 200ms delay between requests

# Directories
METADATA_DIR = Path(__file__).parent.parent.parent / "data" / "metadata"
PDF_DIR = Path(__file__).parent.parent.parent / "data" / "pdfs"
FAILED_FILE = METADATA_DIR / "failed_downloads_manual.csv"
CHECKPOINT_FILE = PDF_DIR / ".multi_source_checkpoint.json"

PDF_DIR.mkdir(parents=True, exist_ok=True)


class MultiSourceDownloader:
    """Download PDFs using multiple sources"""
    
    def __init__(self, email: str, semantic_scholar_key: Optional[str] = None):
        self.email = email
        self.semantic_scholar_key = semantic_scholar_key
        self.downloaded: Set[str] = set()
        self.failed: Set[str] = set()
        self.should_save_checkpoint = True
        
        # Load checkpoint
        self.load_checkpoint()
        
        # Setup signal handlers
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
        if CHECKPOINT_FILE.exists():
            try:
                with open(CHECKPOINT_FILE, 'r') as f:
                    data = json.load(f)
                    self.downloaded = set(data.get("downloaded", []))
                    self.failed = set(data.get("failed", []))
                    logger.info(f"Loaded checkpoint: {len(self.downloaded)} downloaded, {len(self.failed)} failed")
            except Exception as e:
                logger.warning(f"Failed to load checkpoint: {e}")
                self.downloaded = set()
                self.failed = set()
        else:
            logger.debug("No checkpoint file found, starting fresh")
    
    def save_checkpoint(self):
        """Save download progress to checkpoint"""
        if not self.should_save_checkpoint:
            return
        
        try:
            CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp_file = CHECKPOINT_FILE.with_suffix('.tmp')
            data = {
                "downloaded": list(self.downloaded),
                "failed": list(self.failed),
                "timestamp": datetime.now().isoformat()
            }
            with open(temp_file, 'w') as f:
                json.dump(data, f, indent=2)
            temp_file.replace(CHECKPOINT_FILE)
            logger.debug(f"Checkpoint saved to {CHECKPOINT_FILE}")
        except Exception as e:
            logger.error(f"Failed to save checkpoint: {e}")
    
    def try_unpaywall(self, doi: str) -> Optional[str]:
        """Try to get PDF URL from Unpaywall"""
        if not doi or not self.email:
            return None
        
        try:
            url = f"{UNPAYWALL_BASE_URL}/{doi}?email={self.email}"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            # Check best OA location
            best_location = data.get("best_oa_location")
            if best_location:
                pdf_url = best_location.get("url_for_pdf")
                if pdf_url:
                    return pdf_url
            
            # Check other locations
            oa_locations = data.get("oa_locations", [])
            for location in oa_locations:
                pdf_url = location.get("url_for_pdf")
                if pdf_url:
                    return pdf_url
            
            return None
        except Exception as e:
            logger.debug(f"Unpaywall failed for {doi}: {e}")
            return None
    
    def try_semantic_scholar(self, doi: str) -> Optional[str]:
        """Try to get PDF URL from Semantic Scholar"""
        if not doi or not self.semantic_scholar_key:
            return None
        
        try:
            headers = {"x-api-key": self.semantic_scholar_key}
            url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}"
            params = {"fields": "openAccessPdf,url"}
            response = requests.get(url, headers=headers, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            pdf_info = data.get("openAccessPdf")
            if pdf_info and pdf_info.get("url"):
                return pdf_info["url"]
            
            return None
        except Exception as e:
            logger.debug(f"Semantic Scholar failed for {doi}: {e}")
            return None
    
    def try_crossref(self, doi: str) -> Optional[str]:
        """Try to get PDF URL from Crossref"""
        if not doi:
            return None
        
        try:
            url = f"https://api.crossref.org/works/{doi}"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            message = data.get("message", {})
            links = message.get("link", [])
            for link in links:
                content_type = link.get("content-type", "")
                if "application/pdf" in content_type or "pdf" in content_type.lower():
                    pdf_url = link.get("URL") or link.get("url")
                    if pdf_url:
                        return pdf_url
            
            return None
        except Exception as e:
            logger.debug(f"Crossref failed for {doi}: {e}")
            return None
    
    def try_arxiv(self, doi: str, pmcid: Optional[str] = None) -> Optional[str]:
        """Try to get PDF from arXiv if DOI is an arXiv ID"""
        if not doi:
            return None
        
        # Check if it's an arXiv DOI (10.48550/arXiv.XXXX.XXXXX)
        if "arxiv" in doi.lower():
            # Extract arXiv ID
            arxiv_id = None
            if "/" in doi:
                parts = doi.split("/")
                if len(parts) > 1:
                    arxiv_id = parts[-1].replace("arXiv.", "").strip()
            
            if arxiv_id:
                pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                return pdf_url
        
        return None
    
    def try_pmc_direct(self, pmcid: Optional[str] = None) -> Optional[str]:
        """Try to get PDF directly from PMC"""
        if not pmcid:
            return None
        
        # Clean PMCID (remove PMC prefix if present, handle float/NaN)
        try:
            pmc_str = str(pmcid).strip()
            if pd.isna(pmcid) or not pmc_str or pmc_str.lower() == 'nan':
                return None
            
            # Remove PMC prefix if present
            pmc_id = pmc_str.replace("PMC", "").replace("pmc", "").strip()
            if not pmc_id or not pmc_id.isdigit():
                return None
            
            # PMC direct PDF URL pattern (append main filename or use default)
            # PMC often serves PDFs at /pdf/ endpoint
            pdf_url = f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{pmc_id}/pdf/"
            return pdf_url
        except Exception as e:
            logger.debug(f"Error processing PMCID {pmcid}: {e}")
            return None
    
    def download_pdf(self, pdf_url: str, paper_id: str) -> bool:
        """Download PDF from URL and save to pdf_dir"""
        pdf_path = PDF_DIR / f"{paper_id}.pdf"
        
        # Skip if already downloaded
        if pdf_path.exists():
            return True
        
        try:
            session = requests.Session()
            headers = {
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Accept': 'application/pdf,application/octet-stream,*/*',
                'Accept-Language': 'en-US,en;q=0.9',
            }
            
            response = session.get(pdf_url, timeout=30, allow_redirects=True, stream=True, headers=headers)
            response.raise_for_status()
            
            # Check content type
            content_type = response.headers.get("content-type", "").lower()
            if "text/html" in content_type:
                logger.debug(f"Got HTML instead of PDF from {pdf_url}")
                return False
            
            # Save PDF
            bytes_written = 0
            with open(pdf_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        bytes_written += len(chunk)
            
            # Verify file
            if pdf_path.stat().st_size < 1000:
                pdf_path.unlink()
                return False
            
            # Check PDF magic bytes
            with open(pdf_path, 'rb') as f:
                header = f.read(4)
                if header != b'%PDF':
                    pdf_path.unlink()
                    return False
            
            logger.info(f"✓ Downloaded PDF: {pdf_path.name} ({pdf_path.stat().st_size:,} bytes)")
            return True
            
        except Exception as e:
            logger.debug(f"Failed to download PDF from {pdf_url}: {e}")
            if pdf_path.exists():
                pdf_path.unlink()
            return False
    
    def try_download_paper(self, paper: Dict) -> Optional[str]:
        """Try to download a paper using all available sources"""
        paper_id = paper.get("paper_id", "")
        doi = paper.get("doi", "")
        pmcid = paper.get("pmcid", "")
        
        # Skip if already downloaded
        if paper_id in self.downloaded:
            return "already_downloaded"
        
        # Skip if already failed
        if paper_id in self.failed:
            return None
        
        # Try sources in order
        pdf_url = None
        source = None
        
        # 1. Try PMC direct FIRST (if we have PMCID) - most reliable for PMC papers
        if pmcid and pd.notna(pmcid) and pmcid:
            pmcid_str = str(pmcid).strip()
            if pmcid_str and (pmcid_str.startswith("PMC") or pmcid_str.isdigit()):
                logger.debug(f"Trying PMC direct for {paper_id} (PMCID: {pmcid_str})")
                pdf_url = self.try_pmc_direct(pmcid_str)
                if pdf_url:
                    source = "pmc_direct"
        
        # 2. Try Semantic Scholar (often finds OA copies Unpaywall misses)
        if not pdf_url and self.semantic_scholar_key and doi and pd.notna(doi):
            logger.debug(f"Trying Semantic Scholar for {paper_id}")
            pdf_url = self.try_semantic_scholar(str(doi))
            if pdf_url:
                source = "semantic_scholar"
        
        # 3. Try arXiv (for arXiv papers)
        if not pdf_url and doi and pd.notna(doi):
            logger.debug(f"Trying arXiv for {paper_id}")
            pdf_url = self.try_arxiv(str(doi), pmcid)
            if pdf_url:
                source = "arxiv"
        
        # 4. Try Unpaywall (retry - sometimes different locations work)
        if not pdf_url and doi and pd.notna(doi):
            logger.debug(f"Trying Unpaywall for {paper_id}")
            pdf_url = self.try_unpaywall(str(doi))
            if pdf_url:
                source = "unpaywall"
        
        # 5. Try Crossref (last resort)
        if not pdf_url and doi and pd.notna(doi):
            logger.debug(f"Trying Crossref for {paper_id}")
            pdf_url = self.try_crossref(str(doi))
            if pdf_url:
                source = "crossref"
        
        # Try to download if we found a URL
        if pdf_url:
            logger.debug(f"Found PDF URL from {source}: {pdf_url[:80]}...")
            if self.download_pdf(pdf_url, paper_id):
                self.downloaded.add(paper_id)
                return source
            else:
                logger.debug(f"Download failed for {paper_id} from {source}")
                return None
        else:
            logger.debug(f"No PDF URL found for {paper_id} from any source")
            return None
    
    def process_failed_papers(self, max_papers: Optional[int] = None):
        """Process papers from failed_downloads_manual.csv"""
        if not FAILED_FILE.exists():
            logger.error(f"Failed downloads file not found: {FAILED_FILE}")
            return
        
        logger.info(f"Loading failed papers from {FAILED_FILE}")
        df_failed = pd.read_csv(FAILED_FILE)
        logger.info(f"Loaded {len(df_failed)} failed papers")
        
        if max_papers:
            df_failed = df_failed.head(max_papers)
            logger.info(f"Limited to {max_papers} papers for testing")
        
        results = {}
        success_count = 0
        failed_count = 0
        
        logger.info("=" * 80)
        logger.info("Starting multi-source download process...")
        logger.info("=" * 80)
        
        try:
            for idx, paper in tqdm(df_failed.iterrows(), total=len(df_failed), desc="Downloading PDFs"):
                paper_dict = paper.to_dict()
                paper_id = paper_dict.get("paper_id", "")
                
                if not paper_id:
                    continue
                
                # Skip if already in downloaded set
                if paper_id in self.downloaded:
                    continue
                
                # Try to download
                source = self.try_download_paper(paper_dict)
                
                if source and source != "already_downloaded":
                    success_count += 1
                    results[paper_id] = source
                    logger.info(f"[{success_count}] ✓ Success ({source}): {paper_id[:60]}...")
                elif source == "already_downloaded":
                    logger.debug(f"Skipped (already downloaded): {paper_id}")
                else:
                    failed_count += 1
                    self.failed.add(paper_id)
                    logger.debug(f"Failed: {paper_id}")
                
                # Rate limiting
                time.sleep(RATE_LIMIT_DELAY)
                
                # Save checkpoint every 10 papers
                if (success_count + failed_count) % 10 == 0:
                    self.save_checkpoint()
        
        except KeyboardInterrupt:
            logger.info("\nInterrupted by user")
        finally:
            self.save_checkpoint()
        
        # Summary
        logger.info("=" * 80)
        logger.info("Multi-Source Download Summary")
        logger.info("=" * 80)
        logger.info(f"Total papers processed: {len(df_failed)}")
        logger.info(f"Successfully downloaded: {success_count}")
        logger.info(f"Failed (all sources): {failed_count}")
        logger.info(f"Already downloaded: {len(self.downloaded) - success_count}")
        
        if results:
            logger.info("\nSuccess by source:")
            source_counts = {}
            for source in results.values():
                source_counts[source] = source_counts.get(source, 0) + 1
            for source, count in sorted(source_counts.items(), key=lambda x: x[1], reverse=True):
                logger.info(f"  {source:20s}: {count}")
        
        logger.info("=" * 80)


def main():
    """Main entry point"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Multi-source PDF downloader for failed papers")
    parser.add_argument("--email", type=str, default=UNPAYWALL_EMAIL,
                       help="Email for Unpaywall API")
    parser.add_argument("--semantic-scholar-key", type=str, default=SEMANTIC_SCHOLAR_API_KEY,
                       help="Semantic Scholar API key (optional but recommended)")
    parser.add_argument("--max-papers", type=int, default=None,
                       help="Maximum number of papers to process (for testing)")
    
    args = parser.parse_args()
    
    if not args.email:
        logger.error("Email required for Unpaywall API. Set UNPAYWALL_EMAIL or use --email")
        sys.exit(1)
    
    downloader = MultiSourceDownloader(args.email, args.semantic_scholar_key)
    downloader.process_failed_papers(max_papers=args.max_papers)


if __name__ == "__main__":
    main()

