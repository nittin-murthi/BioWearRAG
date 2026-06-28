"""
PDF → Structured Text Pipeline using GROBID

Parses scholarly PDFs with GROBID, extracts tables/captions, and applies quality gates.
Outputs structured text for RAG.

Requirements:
- Docker (for GROBID server)
- grobid-client-python
- pymupdf (for table extraction)
- Optional: camelot-py or tabula-py for advanced table extraction
"""

import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json
import re
from datetime import datetime
import subprocess
import time
import requests

try:
    from grobid_client.grobid_client import GrobidClient
    GROBID_AVAILABLE = True
except ImportError:
    print("ERROR: grobid-client-python not installed.")
    print("Install with: pip install grobid-client-python")
    GROBID_AVAILABLE = False
    # Create a dummy class for type checking
    class GrobidClient:
        def __init__(self, *args, **kwargs):
            pass
        def process_pdf(self, *args, **kwargs):
            return None

try:
    import fitz  # PyMuPDF
except ImportError:
    print("ERROR: pymupdf not installed.")
    print("Install with: pip install pymupdf")
    sys.exit(1)

import pandas as pd
from lxml import etree

# Paths
BASE_DIR = Path(__file__).parent.parent.parent
PDF_DIR = BASE_DIR / "data" / "pdfs"
PARSED_DIR = BASE_DIR / "data" / "parsed"
METADATA_CSV = BASE_DIR / "data" / "metadata" / "pdf_metadata.csv"

# GROBID Configuration
GROBID_SERVER = os.getenv("GROBID_SERVER", "http://localhost:8070")
GROBID_TIMEOUT = 60  # seconds

# Quality Gate Thresholds
MIN_WORDS = 800
MAX_NON_ALPHANUMERIC_RATIO = 0.40
MIN_SECTION_HEADERS = 2  # Minimum number of section headers expected

# Create output directories
PARSED_DIR.mkdir(parents=True, exist_ok=True)
(PARSED_DIR / "tei").mkdir(exist_ok=True)  # TEI XML files
(PARSED_DIR / "structured_text").mkdir(exist_ok=True)  # Structured text output
(PARSED_DIR / "tables").mkdir(exist_ok=True)  # Extracted tables


class PDFParser:
    """Main PDF parser using GROBID"""
    
    def __init__(self, grobid_server: str = GROBID_SERVER):
        self.grobid_server = grobid_server
        if not GROBID_AVAILABLE:
            raise ImportError("grobid-client-python is not installed")
        # Initialize GrobidClient with proper parameters
        self.client = GrobidClient(grobid_server=grobid_server)
        self.quality_scores = {}
    
    def check_grobid_server(self) -> bool:
        """Check if GROBID server is running"""
        try:
            import requests
            response = requests.get(f"{self.grobid_server}/api/isalive", timeout=5)
            return response.status_code == 200
        except Exception:
            return False
    
    def parse_pdf_grobid(self, pdf_path: Path) -> Optional[etree.Element]:
        """Parse PDF with GROBID and return TEI XML"""
        try:
            # Process PDF with GROBID using the REST API directly for more control
            # The grobid-client library sometimes returns file paths instead of XML
            # So we'll use requests to call GROBID API directly
            
            # Prepare the PDF file for upload
            with open(pdf_path, 'rb') as pdf_file:
                files = {'input': (pdf_path.name, pdf_file, 'application/pdf')}
                params = {
                    'generateIDs': '1',
                    'consolidateHeader': '1',
                    'consolidateCitations': '1',
                    'includeRawCitations': '1',
                    'includeRawAffiliations': '1',
                    'teiCoordinates': '1',
                    'segmentSentences': '1',
                }
                
                # Call GROBID API directly
                api_url = f"{self.grobid_server}/api/processFulltextDocument"
                response = requests.post(api_url, files=files, params=params, timeout=GROBID_TIMEOUT)
                
                if response.status_code == 200:
                    # Get XML content directly from response
                    xml_content = response.content
                    if xml_content and xml_content.strip().startswith(b'<'):
                        return etree.fromstring(xml_content)
                    else:
                        # Might be HTML error page
                        print(f"    ⚠️  GROBID returned non-XML content (status 200)")
                        return None
                else:
                    print(f"    ⚠️  GROBID API returned status {response.status_code}")
                    return None
            
            # Fallback to process_pdf if direct API call fails (shouldn't reach here)
            result = self.client.process_pdf(
                "processFulltextDocument",
                str(pdf_path),
                generateIDs=True,
                consolidate_header=True,
                consolidate_citations=True,
                include_raw_citations=True,
                include_raw_affiliations=True,
                tei_coordinates=True,
                segment_sentences=True,
            )
            
            # Debug: print result structure (only if verbose)
            DEBUG_GROBID = os.getenv("DEBUG_GROBID", "false").lower() == "true"
            if DEBUG_GROBID and result:
                print(f"    DEBUG: result type: {type(result)}, length: {len(result) if hasattr(result, '__len__') else 'N/A'}")
                if len(result) > 0:
                    print(f"    DEBUG: result[0] type: {type(result[0])}, value preview: {str(result[0])[:100] if result[0] else 'None'}")
            
            if result and len(result) > 0:
                first_result = result[0]
                
                # Handle different return formats
                if isinstance(first_result, tuple):
                    # Standard format: (status_code, tei_xml_string_or_path)
                    if len(first_result) == 2:
                        status_code, tei_xml = first_result
                    elif len(first_result) > 2:
                        # More than 2 values - take first two
                        status_code = first_result[0]
                        tei_xml = first_result[1]
                    else:
                        # Single value in tuple
                        tei_xml = first_result[0] if first_result else None
                        status_code = 200 if tei_xml else 500
                elif isinstance(first_result, list):
                    # List format
                    if len(first_result) >= 2:
                        status_code = first_result[0]
                        tei_xml = first_result[1]
                    else:
                        tei_xml = first_result[0] if first_result else None
                        status_code = 200 if tei_xml else 500
                else:
                    # Single value - assume it's the XML string or path
                    tei_xml = first_result
                    status_code = 200
                
                # Debug: show what we got
                DEBUG_GROBID = os.getenv("DEBUG_GROBID", "false").lower() == "true"
                if DEBUG_GROBID:
                    print(f"    DEBUG: status_code={status_code}, tei_xml type={type(tei_xml)}")
                    if tei_xml:
                        preview = str(tei_xml)[:200] if tei_xml else "None"
                        print(f"    DEBUG: tei_xml preview: {preview}")
                
                # Check status code first
                if status_code != 200:
                    print(f"    ⚠️  GROBID returned status {status_code}")
                    if tei_xml:
                        error_msg = str(tei_xml)[:200] if tei_xml else "Unknown error"
                        print(f"    Error message: {error_msg}")
                    return None
                
                # If we have XML and status is OK
                if tei_xml:
                    xml_content = None
                    tei_xml_str = str(tei_xml).strip()
                    
                    # Strategy 1: Check if it's bytes (direct XML content)
                    if isinstance(tei_xml, bytes):
                        xml_content = tei_xml
                        if DEBUG_GROBID:
                            print(f"    DEBUG: Got XML as bytes ({len(xml_content)} bytes)")
                    
                    # Strategy 2: Check if it's a string that looks like XML
                    elif isinstance(tei_xml, str) and tei_xml_str.startswith('<'):
                        xml_content = tei_xml.encode('utf-8')
                        if DEBUG_GROBID:
                            print(f"    DEBUG: Got XML as string ({len(xml_content)} bytes)")
                    
                    # Strategy 3: Check if it's a file path (absolute or relative)
                    elif isinstance(tei_xml, str):
                        # Check if it looks like a file path (starts with / or contains path separators)
                        is_likely_path = (
                            tei_xml_str.startswith('/') or 
                            '/' in tei_xml_str or 
                            '\\' in tei_xml_str or
                            (os.path.sep in tei_xml_str and not tei_xml_str.startswith('<'))
                        )
                        
                        if is_likely_path:
                            # Try the path as-is first
                            if os.path.exists(tei_xml_str) and os.path.isfile(tei_xml_str):
                                if DEBUG_GROBID:
                                    print(f"    DEBUG: Reading XML from file: {tei_xml_str}")
                                try:
                                    with open(tei_xml_str, 'rb') as f:
                                        xml_content = f.read()
                                except Exception as e:
                                    if DEBUG_GROBID:
                                        print(f"    DEBUG: Error reading file: {e}")
                            else:
                                # File doesn't exist - check if it's a directory or incomplete path
                                # First check if it's a directory
                                if os.path.isdir(tei_xml_str):
                                    if DEBUG_GROBID:
                                        print(f"    DEBUG: Response is a directory, looking for XML files...")
                                    try:
                                        xml_files = list(Path(tei_xml_str).glob("*.xml"))
                                        if xml_files:
                                            # Get the most recent XML file
                                            xml_file = max(xml_files, key=lambda p: p.stat().st_mtime)
                                            with open(xml_file, 'rb') as f:
                                                xml_content = f.read()
                                            if DEBUG_GROBID:
                                                print(f"    DEBUG: Found XML file in directory: {xml_file}")
                                    except Exception as e:
                                        if DEBUG_GROBID:
                                            print(f"    DEBUG: Error reading from directory: {e}")
                                
                                # If still no content, check if path might be incomplete or in different locations
                                if xml_content is None:
                                    # Check if it's in the current directory or relative paths
                                    possible_paths = [
                                        tei_xml_str,
                                        os.path.join(os.getcwd(), tei_xml_str),
                                        os.path.join(os.path.dirname(str(pdf_path)), tei_xml_str),
                                    ]
                                    
                                    # Also check if basename exists in common locations
                                    basename = os.path.basename(tei_xml_str)
                                    import tempfile
                                    possible_paths.extend([
                                        os.path.join(tempfile.gettempdir(), basename),
                                        os.path.join('/tmp', basename),
                                        os.path.join(os.getcwd(), basename),
                                    ])
                                    
                                    # Check if path might be a directory that contains XML files
                                    for path in possible_paths[:3]:  # Check first few as directories
                                        if os.path.isdir(path):
                                            try:
                                                xml_files = list(Path(path).glob("*.xml"))
                                                if xml_files:
                                                    xml_file = max(xml_files, key=lambda p: p.stat().st_mtime)
                                                    possible_paths.append(str(xml_file))
                                            except:
                                                pass
                                    
                                    for path in possible_paths:
                                        if os.path.exists(path) and os.path.isfile(path):
                                            if DEBUG_GROBID:
                                                print(f"    DEBUG: Found file at: {path}")
                                            try:
                                                with open(path, 'rb') as f:
                                                    xml_content = f.read()
                                                break
                                            except:
                                                continue
                    
                    # Strategy 4: Try to convert to string and check again
                    if xml_content is None:
                        xml_str = str(tei_xml).strip()
                        if xml_str.startswith('<'):
                            xml_content = xml_str.encode('utf-8')
                        elif os.path.exists(xml_str) and os.path.isfile(xml_str):
                            try:
                                with open(xml_str, 'rb') as f:
                                    xml_content = f.read()
                            except:
                                pass
                    
                    # If we still don't have content, show error with more info
                    if xml_content is None:
                        print(f"    ⚠️  Could not extract XML from response")
                        print(f"    Response type: {type(tei_xml)}")
                        print(f"    Response value: {tei_xml_str[:200]}")
                        if isinstance(tei_xml, str) and tei_xml_str.startswith('/'):
                            print(f"    Note: This looks like a file path. Checking if file exists...")
                            if os.path.exists(tei_xml_str):
                                print(f"    File exists but couldn't read it")
                            else:
                                print(f"    File does not exist at this path")
                        return None
                    
                    # Validate XML content before parsing
                    if len(xml_content) == 0:
                        print(f"    ⚠️  XML content is empty")
                        return None
                    
                    # Check if it looks like XML
                    try:
                        xml_preview = xml_content[:100].decode('utf-8', errors='ignore')
                        if not xml_preview.strip().startswith('<'):
                            print(f"    ⚠️  Content doesn't look like XML (starts with: {xml_preview[:50]})")
                            return None
                    except:
                        pass
                    
                    # Parse XML
                    try:
                        return etree.fromstring(xml_content)
                    except etree.XMLSyntaxError as e:
                        print(f"    ⚠️  XML parsing error: {e}")
                        # Show first 500 chars of what we got
                        preview = xml_content[:500].decode('utf-8', errors='ignore')
                        print(f"    Response preview: {preview}")
                        return None
                else:
                    print(f"    ⚠️  GROBID returned empty response")
                    return None
            
            return None
        except ValueError as e:
            # This is the "too many values to unpack" error
            print(f"  ✗ GROBID return format error: {e}")
            print(f"    Result structure: {result if 'result' in locals() else 'N/A'}")
            return None
        except Exception as e:
            print(f"  ✗ GROBID parsing error: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def extract_structured_text(self, tei_xml: etree.Element) -> Dict[str, any]:
        """Extract structured text from TEI XML"""
        result = {
            'title': None,
            'abstract': None,
            'sections': [],
            'references': [],
            'full_text': '',
            'word_count': 0,
        }
        
        ns = '{http://www.tei-c.org/ns/1.0}'
        
        # Extract title
        title_elem = tei_xml.find(f'.//{ns}titleStmt/{ns}title')
        if title_elem is not None:
            result['title'] = ''.join(title_elem.itertext()).strip()
        
        # Extract abstract
        abstract_elem = tei_xml.find(f'.//{ns}abstract')
        if abstract_elem is not None:
            result['abstract'] = ''.join(abstract_elem.itertext()).strip()
        
        # Extract body content - get main content sections only (exclude acknowledgements, references, etc.)
        body = tei_xml.find(f'.//{ns}body')
        if body is not None:
            # Get all top-level divs in body
            all_divs = body.findall(f'{ns}div')
            
            # If no top-level divs, get all divs recursively
            if len(all_divs) == 0:
                all_divs = body.findall(f'.//{ns}div')
            
            # Keywords to exclude (case-insensitive)
            exclude_keywords = [
                'acknowledg', 'acknowledgment', 'acknowledgement',
                'reference', 'references', 'bibliography', 'bibliographie',
                'appendix', 'appendices',
                'supplement', 'supplementary',
                'author contribution', 'contributions',
                'competing interest', 'conflict of interest', 'conflicts of interest',
                'funding', 'funding information',
                'data availability', 'availability of data',
                'ethics', 'ethical',
                'abbreviation', 'abbreviations',
                'notation', 'notations',
                'glossary',
                'author information', 'corresponding author',
                'copyright', 'license',
            ]
            
            for div in all_divs:
                section_head = div.find(f'{ns}head')
                heading_text = ''
                if section_head is not None:
                    heading_text = ''.join(section_head.itertext()).strip()
                
                # Check if this section should be excluded
                heading_lower = heading_text.lower()
                should_exclude = False
                
                # Check div type attribute
                div_type = div.get('type', '').lower()
                if div_type in ['acknowledgement', 'acknowledgment', 'reference', 'references', 'appendix', 'back']:
                    should_exclude = True
                
                # Check heading text for exclusion keywords
                if not should_exclude and heading_text:
                    for keyword in exclude_keywords:
                        if keyword in heading_lower:
                            should_exclude = True
                            break
                
                # Skip excluded sections
                if should_exclude:
                    continue
                
                section_text = ''.join(div.itertext()).strip()
                
                if section_text:
                    result['sections'].append({
                        'heading': heading_text,
                        'content': section_text,
                    })
        
        # Extract references (but we won't include them in full_text - just for metadata if needed)
        # Note: We're NOT including references in the final text output to save storage
        refs = tei_xml.findall(f'.//{ns}listBibl/{ns}biblStruct')
        for ref in refs:
            ref_text = ''.join(ref.itertext()).strip()
            if ref_text:
                result['references'].append(ref_text)
        # We keep references list but don't add to full_text
        
        # Build full text - include title, abstract, and all sections
        text_parts = []
        if result['title']:
            text_parts.append(f"Title: {result['title']}")
        if result['abstract']:
            text_parts.append(f"Abstract: {result['abstract']}")
        
        # Add all section content
        for section in result['sections']:
            if section['heading']:
                text_parts.append(f"\n{section['heading']}\n")
            text_parts.append(section['content'])
        
        # Build initial full text to check word count
        initial_full_text = '\n'.join(text_parts)
        initial_word_count = len(initial_full_text.split())
        
        # If we still have very little text, try extracting all text from body directly
        # BUT filter out excluded sections even when extracting full body text
        if initial_word_count < 500 and body is not None:
            # Extract body text but exclude back matter (acknowledgements, references, etc.)
            body_text_parts = []
            
            # Get all top-level divs and filter
            all_divs = body.findall(f'{ns}div')
            exclude_keywords = [
                'acknowledg', 'reference', 'bibliography', 'appendix', 'supplement',
                'author contribution', 'funding', 'data availability', 'ethics',
                'abbreviation', 'glossary', 'copyright', 'license'
            ]
            
            for div in all_divs:
                div_head = div.find(f'{ns}head')
                heading = ''.join(div_head.itertext()).strip() if div_head is not None else ''
                div_type = div.get('type', '').lower()
                
                # Skip excluded sections
                if div_type in ['acknowledgement', 'reference', 'appendix', 'back']:
                    continue
                if heading and any(kw in heading.lower() for kw in exclude_keywords):
                    continue
                
                div_text = ''.join(div.itertext()).strip()
                if div_text:
                    if heading:
                        body_text_parts.append(f"\n{heading}\n")
                    body_text_parts.append(div_text)
            
            body_text = '\n'.join(body_text_parts)
            body_word_count = len(body_text.split())
            
            if body_word_count > initial_word_count * 1.5:  # Body has significantly more text
                # Use filtered body text
                text_parts = []
                if result['title']:
                    text_parts.append(f"Title: {result['title']}")
                if result['abstract']:
                    text_parts.append(f"Abstract: {result['abstract']}")
                text_parts.append(body_text)
        
        result['full_text'] = '\n'.join(text_parts)
        result['word_count'] = len(result['full_text'].split())
        
        return result
    
    def extract_tables_pymupdf(self, pdf_path: Path) -> List[Dict]:
        """Extract tables using PyMuPDF"""
        tables = []
        
        try:
            doc = fitz.open(str(pdf_path))
            
            for page_num in range(len(doc)):
                page = doc[page_num]
                
                # Find tables on page
                tabs = page.find_tables()
                
                for tab_idx, tab in enumerate(tabs):
                    try:
                        # Extract table data
                        table_data = tab.extract()
                        
                        # Get table caption (look for text near table)
                        caption = self._find_table_caption(page, tab.bbox)
                        
                        tables.append({
                            'page': page_num + 1,
                            'table_index': tab_idx + 1,
                            'data': table_data,
                            'caption': caption,
                            'bbox': list(tab.bbox),
                        })
                    except Exception as e:
                        print(f"    ⚠️  Error extracting table {tab_idx + 1} on page {page_num + 1}: {e}")
                        continue
            
            doc.close()
        except Exception as e:
            print(f"  ⚠️  PyMuPDF table extraction error: {e}")
        
        return tables
    
    def _find_table_caption(self, page, table_bbox) -> Optional[str]:
        """Find caption text near a table"""
        # Look for text above the table (within reasonable distance)
        text_blocks = page.get_text("blocks")
        
        table_top = table_bbox[1]
        caption_candidates = []
        
        for block in text_blocks:
            block_bottom = block[3]  # y1 coordinate
            # Check if block is above table and close enough
            if block_bottom < table_top and (table_top - block_bottom) < 100:
                text = block[4].strip()
                # Check if it looks like a caption (starts with "Table", "Figure", etc.)
                if re.match(r'^(Table|Figure|Fig\.)\s+\d+', text, re.IGNORECASE):
                    caption_candidates.append((table_top - block_bottom, text))
        
        if caption_candidates:
            # Return the closest caption
            caption_candidates.sort(key=lambda x: x[0])
            return caption_candidates[0][1]
        
        return None
    
    def calculate_quality_score(self, structured_text: Dict, tables: List[Dict]) -> Dict[str, any]:
        """Calculate parse quality score and apply quality gates"""
        score = {
            'word_count': structured_text.get('word_count', 0),
            'non_alphanumeric_ratio': 0.0,
            'section_count': len(structured_text.get('sections', [])),
            'table_count': len(tables),
            'has_title': bool(structured_text.get('title')),
            'has_abstract': bool(structured_text.get('abstract')),
            'quality_score': 0.0,
            'passed_gates': True,
            'rejection_reasons': [],
        }
        
        full_text = structured_text.get('full_text', '')
        
        # Calculate non-alphanumeric ratio
        if full_text:
            non_alnum = sum(1 for c in full_text if not c.isalnum() and not c.isspace())
            total_chars = len(full_text)
            if total_chars > 0:
                score['non_alphanumeric_ratio'] = non_alnum / total_chars
        
        # Quality gates (hard rules)
        if score['word_count'] < MIN_WORDS:
            score['passed_gates'] = False
            score['rejection_reasons'].append(f"Word count too low: {score['word_count']} < {MIN_WORDS}")
        
        if score['non_alphanumeric_ratio'] > MAX_NON_ALPHANUMERIC_RATIO:
            score['passed_gates'] = False
            score['rejection_reasons'].append(
                f"Non-alphanumeric ratio too high: {score['non_alphanumeric_ratio']:.2%} > {MAX_NON_ALPHANUMERIC_RATIO:.2%}"
            )
        
        # Check for section headers
        if score['section_count'] < MIN_SECTION_HEADERS:
            # Check if it's a huge text blob (no structure)
            if score['word_count'] > 2000 and score['section_count'] == 0:
                score['passed_gates'] = False
                score['rejection_reasons'].append(
                    f"Missing section headers: {score['section_count']} sections found, expected at least {MIN_SECTION_HEADERS}"
                )
        
        # Calculate quality score (0-1)
        # Base score from word count
        word_score = min(1.0, score['word_count'] / 2000)  # Normalize to 2000 words = 1.0
        
        # Penalize high non-alphanumeric ratio
        char_score = max(0.0, 1.0 - (score['non_alphanumeric_ratio'] / MAX_NON_ALPHANUMERIC_RATIO))
        
        # Bonus for structure
        structure_score = min(1.0, score['section_count'] / 5)  # 5+ sections = 1.0
        
        # Bonus for metadata
        metadata_score = 0.0
        if score['has_title']:
            metadata_score += 0.2
        if score['has_abstract']:
            metadata_score += 0.2
        
        # Weighted average
        score['quality_score'] = (
            0.3 * word_score +
            0.3 * char_score +
            0.2 * structure_score +
            0.2 * metadata_score
        )
        
        return score
    
    def parse_pdf(self, pdf_path: Path, paper_id: str) -> Dict[str, any]:
        """Main parsing function for a single PDF"""
        result = {
            'paper_id': paper_id,
            'pdf_path': str(pdf_path),
            'parsed_at': datetime.now().isoformat(),
            'success': False,
            'structured_text': None,
            'tables': [],
            'quality_score': None,
            'error': None,
        }
        
        try:
            # 1. Parse with GROBID
            print(f"  Parsing with GROBID...")
            tei_xml = self.parse_pdf_grobid(pdf_path)
            
            if tei_xml is None:
                result['error'] = "GROBID parsing failed"
                return result
            
            # Save TEI XML
            tei_path = PARSED_DIR / "tei" / f"{paper_id}.xml"
            with open(tei_path, 'wb') as f:
                etree.ElementTree(tei_xml).write(f, encoding='utf-8', xml_declaration=True, pretty_print=True)
            
            # 2. Extract structured text
            print(f"  Extracting structured text...")
            structured_text = self.extract_structured_text(tei_xml)
            result['structured_text'] = structured_text
            
            # 3. Extract tables
            print(f"  Extracting tables...")
            tables = self.extract_tables_pymupdf(pdf_path)
            result['tables'] = tables
            
            # 4. Calculate quality score
            quality_score = self.calculate_quality_score(structured_text, tables)
            result['quality_score'] = quality_score
            
            # 5. Save structured text
            if quality_score['passed_gates']:
                text_path = PARSED_DIR / "structured_text" / f"{paper_id}.txt"
                with open(text_path, 'w', encoding='utf-8') as f:
                    f.write(structured_text['full_text'])
                
                # Save tables if any
                if tables:
                    tables_path = PARSED_DIR / "tables" / f"{paper_id}_tables.json"
                    with open(tables_path, 'w', encoding='utf-8') as f:
                        json.dump(tables, f, indent=2, ensure_ascii=False)
            
            result['success'] = True
            
        except Exception as e:
            result['error'] = str(e)
            print(f"  ✗ Error: {e}")
        
        return result


def update_metadata_with_quality_scores(parsing_results: List[Dict]):
    """Update metadata CSV with quality scores"""
    if not METADATA_CSV.exists():
        print(f"⚠️  Metadata CSV not found: {METADATA_CSV}")
        return
    
    df = pd.read_csv(METADATA_CSV)
    
    # Add quality score columns if they don't exist
    if 'parse_quality_score' not in df.columns:
        df['parse_quality_score'] = None
        df['parse_word_count'] = None
        df['parse_section_count'] = None
        df['parse_table_count'] = None
        df['parse_passed_gates'] = None
        df['parse_rejection_reasons'] = None
        df['parsed_at'] = None
    
    # Update with parsing results
    for result in parsing_results:
        paper_id = result['paper_id']
        
        if paper_id in df['paper_id'].values:
            idx = df[df['paper_id'] == paper_id].index[0]
            
            if result['success'] and result['quality_score']:
                qs = result['quality_score']
                df.at[idx, 'parse_quality_score'] = qs['quality_score']
                df.at[idx, 'parse_word_count'] = qs['word_count']
                df.at[idx, 'parse_section_count'] = qs['section_count']
                df.at[idx, 'parse_table_count'] = qs['table_count']
                df.at[idx, 'parse_passed_gates'] = qs['passed_gates']
                df.at[idx, 'parse_rejection_reasons'] = '; '.join(qs['rejection_reasons']) if qs['rejection_reasons'] else None
                df.at[idx, 'parsed_at'] = result['parsed_at']
            else:
                df.at[idx, 'parse_quality_score'] = 0.0
                df.at[idx, 'parse_passed_gates'] = False
                df.at[idx, 'parse_rejection_reasons'] = result.get('error', 'Parsing failed')
    
    # Save updated CSV
    df.to_csv(METADATA_CSV, index=False)
    print(f"\n✓ Updated metadata CSV with quality scores")


def main():
    """Main parsing pipeline"""
    print("="*80)
    print("PDF → Structured Text Pipeline (GROBID)")
    print("="*80)
    
    # Check GROBID server
    parser = PDFParser()
    if not parser.check_grobid_server():
        print("\n⚠️  GROBID server is not running!")
        print("\nTo start GROBID server:")
        print("  docker run --rm -p 8070:8070 lfoppiano/grobid:0.8.0")
        print("\nOr use the setup script:")
        print("  python src/pipelines/setup_grobid.py")
        return
    
    print(f"✓ GROBID server is running at {GROBID_SERVER}")
    
    # Load metadata to get paper IDs
    if not METADATA_CSV.exists():
        print(f"\n⚠️  Metadata CSV not found: {METADATA_CSV}")
        print("  Processing all PDFs in data/pdfs/")
        pdf_files = list(PDF_DIR.glob("*.pdf"))
        paper_ids = [f.stem for f in pdf_files]
    else:
        df = pd.read_csv(METADATA_CSV)
        pdf_files = []
        paper_ids = []
        
        for _, row in df.iterrows():
            paper_id = row.get('paper_id') or row.get('filename', '').replace('.pdf', '')
            pdf_path = PDF_DIR / f"{paper_id}.pdf"
            if pdf_path.exists():
                pdf_files.append(pdf_path)
                paper_ids.append(paper_id)
    
    print(f"\nFound {len(pdf_files)} PDFs to process")
    
    # Process PDFs
    parsing_results = []
    passed_count = 0
    failed_count = 0
    rejected_count = 0
    
    for i, (pdf_path, paper_id) in enumerate(zip(pdf_files, paper_ids), 1):
        print(f"\n[{i}/{len(pdf_files)}] Processing: {paper_id}")
        
        result = parser.parse_pdf(pdf_path, paper_id)
        parsing_results.append(result)
        
        if result['success']:
            if result['quality_score']['passed_gates']:
                passed_count += 1
                print(f"  ✓ Parsed successfully (quality: {result['quality_score']['quality_score']:.2f})")
            else:
                rejected_count += 1
                print(f"  ⚠️  Parsed but failed quality gates:")
                for reason in result['quality_score']['rejection_reasons']:
                    print(f"    - {reason}")
        else:
            failed_count += 1
            print(f"  ✗ Parsing failed: {result.get('error', 'Unknown error')}")
        
        # Rate limiting (be nice to GROBID server)
        time.sleep(0.5)
    
    # Update metadata
    print(f"\n{'='*80}")
    print("Updating metadata with quality scores...")
    update_metadata_with_quality_scores(parsing_results)
    
    # Summary
    print(f"\n{'='*80}")
    print("Parsing Summary")
    print("="*80)
    print(f"Total PDFs processed: {len(pdf_files)}")
    print(f"  ✓ Passed quality gates: {passed_count}")
    print(f"  ⚠️  Failed quality gates: {rejected_count}")
    print(f"  ✗ Parsing failed: {failed_count}")
    print(f"\nOutput directories:")
    print(f"  TEI XML: {PARSED_DIR / 'tei'}")
    print(f"  Structured text: {PARSED_DIR / 'structured_text'}")
    print(f"  Tables: {PARSED_DIR / 'tables'}")
    print("="*80)


if __name__ == "__main__":
    main()
