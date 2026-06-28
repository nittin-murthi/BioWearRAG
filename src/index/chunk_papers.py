"""
Section-Aware Chunking Pipeline for Wearables/Materials Papers

Chunks papers by section → subsection → paragraph hierarchy with rich metadata.

Chunk spec:
- Chunk unit: section → subsection → paragraphs
- Max size: 850 tokens
- Overlap: 120 tokens
- Minimum chunk: 120 tokens (merge small ones)

Each chunk includes rich metadata:
- chunk_id, paper_id, collection, title, year, venue
- section_path (e.g., "Methods → Fabrication → Curing")
- fig_table_refs (captions if present)
- doi/pmid, keywords
- citations (optional)
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
import pandas as pd

try:
    import tiktoken
    TOKENIZER = tiktoken.get_encoding("cl100k_base")  # GPT-4/GPT-3.5 tokenizer
except ImportError:
    print("WARNING: tiktoken not installed. Using approximate word-based token counting.")
    print("Install with: pip install tiktoken")
    TOKENIZER = None

# Paths
BASE_DIR = Path(__file__).parent.parent.parent
PARSED_DIR = BASE_DIR / "data" / "parsed"
STRUCTURED_TEXT_DIR = PARSED_DIR / "structured_text"
TABLES_DIR = PARSED_DIR / "tables"
CHUNKS_DIR = BASE_DIR / "data" / "chunks"
METADATA_CSV = BASE_DIR / "data" / "metadata" / "pdf_metadata.csv"

# Chunking parameters
MAX_TOKENS = 850
OVERLAP_TOKENS = 120
MIN_CHUNK_TOKENS = 120

# Create chunks directory
CHUNKS_DIR.mkdir(parents=True, exist_ok=True)


def count_tokens(text: str) -> int:
    """Count tokens in text"""
    if TOKENIZER:
        return len(TOKENIZER.encode(text))
    else:
        # Fallback: approximate 1 token = 0.75 words
        return int(len(text.split()) * 1.33)


def split_into_paragraphs(text: str) -> List[str]:
    """Split text into paragraphs"""
    # Split on double newlines or single newline if followed by capital letter
    paragraphs = re.split(r'\n\s*\n', text.strip())
    # Filter out empty paragraphs
    paragraphs = [p.strip() for p in paragraphs if p.strip()]
    return paragraphs


def merge_small_chunks(chunks: List[Dict], min_tokens: int = MIN_CHUNK_TOKENS) -> List[Dict]:
    """Merge chunks that are too small with adjacent chunks"""
    if not chunks:
        return chunks
    
    merged = []
    i = 0
    
    while i < len(chunks):
        current_chunk = chunks[i].copy()
        current_tokens = count_tokens(current_chunk['text'])
        
        # If chunk is too small, try to merge with next chunk
        if current_tokens < min_tokens and i + 1 < len(chunks):
            next_chunk = chunks[i + 1]
            merged_text = current_chunk['text'] + "\n\n" + next_chunk['text']
            merged_tokens = count_tokens(merged_text)
            
            # If merged chunk is still under max, merge them
            if merged_tokens <= MAX_TOKENS:
                current_chunk['text'] = merged_text
                current_chunk['token_count'] = merged_tokens
                # Update section_path to include both sections
                if current_chunk['section_path'] != next_chunk['section_path']:
                    current_chunk['section_path'] = f"{current_chunk['section_path']} → {next_chunk['section_path']}"
                i += 2  # Skip next chunk since we merged it
            else:
                # Can't merge, keep as is
                i += 1
        else:
            i += 1
        
        merged.append(current_chunk)
    
    return merged


def chunk_with_overlap(text: str, max_tokens: int, overlap_tokens: int, section_path: str, metadata: Dict) -> List[Dict]:
    """Split text into chunks with overlap"""
    chunks = []
    
    # Split into sentences first (better overlap boundaries)
    sentences = re.split(r'(?<=[.!?])\s+', text)
    
    current_chunk = []
    current_tokens = 0
    
    for sentence in sentences:
        sentence_tokens = count_tokens(sentence)
        
        # If adding this sentence would exceed max, finalize current chunk
        if current_tokens + sentence_tokens > max_tokens and current_chunk:
            chunk_text = ' '.join(current_chunk)
            chunks.append({
                'text': chunk_text,
                'token_count': current_tokens,
                'section_path': section_path,
                **metadata
            })
            
            # Start new chunk with overlap (last N tokens from previous chunk)
            overlap_text = ' '.join(current_chunk[-5:])  # Last 5 sentences for overlap
            overlap_text_tokens = count_tokens(overlap_text)
            
            # Only use overlap if it's reasonable size
            if overlap_text_tokens <= overlap_tokens:
                current_chunk = [overlap_text, sentence]
                current_tokens = count_tokens(' '.join(current_chunk))
            else:
                current_chunk = [sentence]
                current_tokens = sentence_tokens
        
        else:
            current_chunk.append(sentence)
            current_tokens += sentence_tokens
    
    # Add final chunk
    if current_chunk:
        chunk_text = ' '.join(current_chunk)
        chunks.append({
            'text': chunk_text,
            'token_count': count_tokens(chunk_text),
            'section_path': section_path,
            **metadata
        })
    
    return chunks


def extract_sections_from_text(text: str) -> List[Dict[str, str]]:
    """Extract sections from structured text file
    
    Format from GROBID parsing:
    Title: {title}
    Abstract: {abstract}
    
    {Section Heading}
    {Section content...}
    
    {Section Heading}
    {Section content...}
    
    Note: Sometimes headings are repeated (e.g., "Introduction\nIntroduction content")
    """
    sections = []
    
    # Extract title and abstract first
    title_match = re.search(r'^Title:\s*(.+?)$', text, flags=re.MULTILINE)
    abstract_match = re.search(r'^Abstract:\s*(.+?)$', text, flags=re.MULTILINE | re.DOTALL)
    
    # Remove title and abstract from text for section extraction
    text = re.sub(r'^Title:.*?$', '', text, flags=re.MULTILINE)
    text = re.sub(r'^Abstract:.*?$', '', text, flags=re.MULTILINE | re.DOTALL)
    
    lines = text.split('\n')
    current_heading = None
    current_content = []
    
    i = 0
    while i < len(lines):
        line = lines[i]
        line_stripped = line.strip()
        
        # Skip empty lines (but preserve them in content if we're in a section)
        if not line_stripped:
            if current_heading:
                current_content.append(line)  # Preserve empty lines in content
            i += 1
            continue
        
        # Check if this looks like a section heading
        # Heading characteristics:
        # 1. Short line (< 100 chars typically)
        # 2. Starts with capital letter
        # 3. Doesn't end with period (usually)
        # 4. Not a sentence (no period in middle)
        
        is_heading_candidate = (
            len(line_stripped) < 100 and
            line_stripped[0].isupper() and
            not line_stripped.endswith('.') and  # Headings usually don't end with period
            line_stripped.count('.') <= 1 and  # Allow one period at end if present
            not re.match(r'^\d+[\.)]\s', line_stripped)  # Not a numbered list item
        )
        
        if is_heading_candidate:
            # Check if next line starts with the same heading text (duplicate heading pattern)
            # Pattern: "Introduction\nIntroductionContent..." -> skip first, use second with heading removed
            if i + 1 < len(lines):
                next_line_stripped = lines[i + 1].strip()
                if next_line_stripped.startswith(line_stripped):
                    # This is a duplicate heading pattern
                    # Save previous section if exists
                    if current_heading and current_content:
                        content_text = '\n'.join(current_content).strip()
                        if content_text:
                            sections.append({
                                'heading': current_heading,
                                'content': content_text,
                            })
                    
                    # Start new section - remove duplicate heading prefix from content
                    current_heading = line_stripped
                    content_without_heading = next_line_stripped[len(line_stripped):].strip()
                    current_content = [content_without_heading] if content_without_heading else []
                    i += 2  # Skip both the heading line and the duplicate line
                    continue
            
            # Not a duplicate pattern - this is a standalone heading
            # Save previous section if exists
            if current_heading and current_content:
                content_text = '\n'.join(current_content).strip()
                if content_text:
                    sections.append({
                        'heading': current_heading,
                        'content': content_text,
                    })
            
            # Start new section
            current_heading = line_stripped
            current_content = []
            i += 1
        
        else:
            # This is content, add to current section
            if current_heading:
                current_content.append(line)
            # If no current heading yet, might be content before first section (skip for now)
            i += 1
    
    # Save final section
    if current_heading and current_content:
        content_text = '\n'.join(current_content).strip()
        if content_text:
            sections.append({
                'heading': current_heading,
                'content': content_text,
            })
    
    return sections


def load_paper_metadata(paper_id: str) -> Dict:
    """Load metadata for a paper from CSV"""
    if not METADATA_CSV.exists():
        return {}
    
    df = pd.read_csv(METADATA_CSV)
    paper_row = df[df['paper_id'] == paper_id]
    
    if len(paper_row) == 0:
        return {}
    
    row = paper_row.iloc[0]
    
    return {
        'paper_id': paper_id,
        'collection': row.get('collection', ''),
        'title': row.get('title', ''),
        'year': int(row.get('year', 0)) if pd.notna(row.get('year')) else None,
        'venue': row.get('venue', ''),
        'doi': row.get('doi', ''),
        'pmid': row.get('pmid', ''),
        'keywords': row.get('keywords', ''),
    }


def load_table_references(paper_id: str) -> List[Dict]:
    """Load table references for a paper"""
    tables_file = TABLES_DIR / f"{paper_id}_tables.json"
    
    if not tables_file.exists():
        return []
    
    try:
        with open(tables_file, 'r', encoding='utf-8') as f:
            tables = json.load(f)
        
        # Extract table captions and references
        table_refs = []
        for table in tables:
            table_refs.append({
                'page': table.get('page', 0),
                'caption': table.get('caption', ''),
                'table_index': table.get('table_index', 0),
            })
        
        return table_refs
    except Exception:
        return []


def chunk_paper(paper_id: str) -> List[Dict]:
    """Chunk a single paper into sections with metadata"""
    structured_text_file = STRUCTURED_TEXT_DIR / f"{paper_id}.txt"
    
    if not structured_text_file.exists():
        return []
    
    # Load structured text
    with open(structured_text_file, 'r', encoding='utf-8') as f:
        text = f.read()
    
    # Load metadata
    metadata = load_paper_metadata(paper_id)
    
    # Load table references
    table_refs = load_table_references(paper_id)
    
    # Extract sections
    sections = extract_sections_from_text(text)
    
    # Extract title and abstract
    title_match = re.search(r'^Title:\s*(.+?)$', text, re.MULTILINE)
    abstract_match = re.search(r'^Abstract:\s*(.+?)$', text, re.MULTILINE | re.DOTALL)
    
    title = title_match.group(1).strip() if title_match else metadata.get('title', '')
    abstract = abstract_match.group(1).strip() if abstract_match else ''
    
    # If no sections were extracted, treat the entire body as one section
    # (This happens for editorials, short papers, or papers without explicit section headers)
    if not sections:
        # Remove title and abstract from text to get body content
        body_text = re.sub(r'^Title:.*?$', '', text, flags=re.MULTILINE)
        body_text = re.sub(r'^Abstract:.*?$', '', body_text, flags=re.MULTILINE | re.DOTALL)
        body_text = body_text.strip()
        
        if body_text:
            # Create a single section from the body text
            sections = [{
                'heading': 'Main Content',  # Generic heading for papers without sections
                'content': body_text,
            }]
        else:
            # If no body content, return empty chunks
            return []
    
    all_chunks = []
    chunk_idx = 0
    
    # Chunk each section
    for section in sections:
        section_heading = section['heading']
        section_content = section['content']
        section_tokens = count_tokens(section_content)
        
        # Create base metadata for this section
        section_metadata = {
            'paper_id': paper_id,
            'collection': metadata.get('collection', ''),
            'title': title,
            'year': metadata.get('year'),
            'venue': metadata.get('venue', ''),
            'doi': metadata.get('doi', ''),
            'pmid': metadata.get('pmid', ''),
            'keywords': metadata.get('keywords', ''),
            'section_path': section_heading,
        }
        
        # Add table references if this section might reference tables
        # (Simple heuristic: check if section mentions "Table" or "Fig")
        section_table_refs = []
        if any(word in section_content.lower() for word in ['table', 'fig', 'figure']):
            section_table_refs = table_refs
        
        section_metadata['fig_table_refs'] = json.dumps(section_table_refs) if section_table_refs else None
        
        # If section fits in one chunk, use it as-is
        if section_tokens <= MAX_TOKENS:
            chunk = {
                'chunk_id': f"{paper_id}_chunk_{chunk_idx:04d}",
                'text': section_content,
                'token_count': section_tokens,
                **section_metadata
            }
            all_chunks.append(chunk)
            chunk_idx += 1
        else:
            # Need to split section into multiple chunks
            section_chunks = chunk_with_overlap(
                section_content,
                MAX_TOKENS,
                OVERLAP_TOKENS,
                section_heading,
                section_metadata
            )
            
            # Assign chunk_ids
            for chunk in section_chunks:
                chunk['chunk_id'] = f"{paper_id}_chunk_{chunk_idx:04d}"
                chunk_idx += 1
            
            all_chunks.extend(section_chunks)
    
    # Merge small chunks
    all_chunks = merge_small_chunks(all_chunks, MIN_CHUNK_TOKENS)
    
    # Reassign chunk_ids after merging
    for i, chunk in enumerate(all_chunks):
        chunk['chunk_id'] = f"{paper_id}_chunk_{i:04d}"
    
    return all_chunks


def main():
    """Main chunking pipeline"""
    print("="*80)
    print("Section-Aware Paper Chunking Pipeline")
    print("="*80)
    
    # Get all parsed papers
    structured_text_files = list(STRUCTURED_TEXT_DIR.glob("*.txt"))
    print(f"\nFound {len(structured_text_files)} structured text files to chunk")
    
    # Load metadata to get paper_ids
    if not METADATA_CSV.exists():
        print(f"\n⚠️  Metadata CSV not found: {METADATA_CSV}")
        print("  Using filenames as paper_ids")
        paper_ids = [f.stem for f in structured_text_files]
    else:
        df_metadata = pd.read_csv(METADATA_CSV)
        # Get paper_ids that have structured text files
        existing_paper_ids = {f.stem for f in structured_text_files}
        paper_ids = df_metadata[df_metadata['paper_id'].isin(existing_paper_ids)]['paper_id'].tolist()
        print(f"  Matching {len(paper_ids)} papers from metadata")
    
    # Chunk each paper
    all_chunks = []
    processed = 0
    failed = 0
    failed_papers = []  # Track failed papers with reasons
    
    for i, paper_id in enumerate(paper_ids, 1):
        print(f"\n[{i}/{len(paper_ids)}] Chunking: {paper_id[:60]}...")
        
        try:
            chunks = chunk_paper(paper_id)
            
            if chunks:
                all_chunks.extend(chunks)
                processed += 1
                print(f"  ✓ Created {len(chunks)} chunks ({sum(c['token_count'] for c in chunks)} total tokens)")
                
                # Save chunks to JSON file
                chunks_file = CHUNKS_DIR / f"{paper_id}_chunks.json"
                with open(chunks_file, 'w', encoding='utf-8') as f:
                    json.dump(chunks, f, indent=2, ensure_ascii=False)
            else:
                # Investigate why no chunks were created
                reason = "No chunks created - investigating..."
                
                # Check if structured text file exists
                structured_text_file = STRUCTURED_TEXT_DIR / f"{paper_id}.txt"
                if not structured_text_file.exists():
                    reason = "Structured text file not found"
                else:
                    # Check file size
                    file_size = structured_text_file.stat().st_size
                    if file_size == 0:
                        reason = "Structured text file is empty"
                    else:
                        # Try to read and check content
                        try:
                            with open(structured_text_file, 'r', encoding='utf-8') as f:
                                content = f.read()
                            if not content.strip():
                                reason = "Structured text file contains only whitespace"
                            else:
                                # Try extracting sections to see what's wrong
                                sections = extract_sections_from_text(content)
                                if len(sections) == 0:
                                    reason = "No sections extracted from structured text"
                                else:
                                    reason = f"Extracted {len(sections)} sections but chunk_paper returned empty list"
                        except Exception as read_error:
                            reason = f"Error reading structured text file: {read_error}"
                
                failed_papers.append({
                    'paper_id': paper_id,
                    'reason': reason,
                    'error_type': 'no_chunks_created'
                })
                print(f"  ⚠️  {reason}")
                failed += 1
        
        except Exception as e:
            error_msg = str(e)
            failed_papers.append({
                'paper_id': paper_id,
                'reason': error_msg,
                'error_type': 'exception'
            })
            print(f"  ✗ Error: {error_msg}")
            failed += 1
            import traceback
            traceback.print_exc()
    
    # Save all chunks to a single JSONL file
    print(f"\n{'='*80}")
    print("Saving all chunks...")
    chunks_jsonl = CHUNKS_DIR / "all_chunks.jsonl"
    with open(chunks_jsonl, 'w', encoding='utf-8') as f:
        for chunk in all_chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + '\n')
    
    # Create summary CSV
    print("Creating summary CSV...")
    df_chunks = pd.DataFrame(all_chunks)
    chunks_csv = CHUNKS_DIR / "chunks_summary.csv"
    df_chunks.to_csv(chunks_csv, index=False)
    
    # Save failed papers report
    if failed_papers:
        failed_report_file = CHUNKS_DIR / "failed_chunking_report.csv"
        df_failed = pd.DataFrame(failed_papers)
        df_failed.to_csv(failed_report_file, index=False)
        print(f"\n⚠️  Saved failed papers report: {failed_report_file}")
    
    # Summary
    print(f"\n{'='*80}")
    print("Chunking Summary")
    print("="*80)
    print(f"Papers processed: {processed}")
    print(f"Papers failed: {failed}")
    print(f"Total chunks created: {len(all_chunks)}")
    print(f"Total tokens: {sum(c['token_count'] for c in all_chunks):,}")
    print(f"Average tokens per chunk: {sum(c['token_count'] for c in all_chunks) / len(all_chunks):.1f}" if all_chunks else "N/A")
    
    # Show failed papers if any
    if failed_papers:
        print(f"\n{'='*80}")
        print("Failed Papers")
        print("="*80)
        for fp in failed_papers:
            print(f"\n  Paper ID: {fp['paper_id']}")
            print(f"  Reason: {fp['reason']}")
            print(f"  Error Type: {fp['error_type']}")
        print(f"\n  Full report saved to: {failed_report_file}")
        print("="*80)
    
    # Chunks by collection
    if all_chunks and 'collection' in all_chunks[0]:
        collections = defaultdict(int)
        for chunk in all_chunks:
            collection = chunk.get('collection', 'unknown')
            collections[collection] += 1
        
        print(f"\nChunks by collection:")
        for collection, count in sorted(collections.items(), key=lambda x: -x[1]):
            print(f"  {collection}: {count} chunks")
    
    print(f"\nOutput files:")
    print(f"  Individual chunk files: {CHUNKS_DIR}/*_chunks.json")
    print(f"  All chunks (JSONL): {chunks_jsonl}")
    print(f"  Summary CSV: {chunks_csv}")
    if failed_papers:
        print(f"  Failed papers report: {failed_report_file}")
    print("="*80)


if __name__ == "__main__":
    main()
