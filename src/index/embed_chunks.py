"""
Embedding Pipeline with Ollama + nomic-embed-text and Qdrant

Generates embeddings for all chunks using Ollama's nomic-embed-text model
and stores them in Qdrant vector database.

Features:
- Uses nomic-embed-text via Ollama API
- Stores embeddings in Qdrant with proper indexing
- Includes metadata: model name, version, embed date
- Configures Qdrant with HNSW indexing and payload indexes
- Checkpoint/resume: Saves progress to checkpoint file
- Graceful shutdown: Signal handlers save checkpoint on interrupt
- Atomic writes: Checkpoint uses temp file then rename
- Automatic resume: Restarts from last checkpoint if interrupted

Requirements:
- Ollama running with nomic-embed-text model
- Qdrant running (Docker recommended)
"""

import json
import os
import sys
import signal
import logging
from pathlib import Path
from typing import List, Dict, Optional, Set
from datetime import datetime
import requests
import time

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import (
        Distance, VectorParams, PointStruct, CollectionStatus,
        HnswConfigDiff, PayloadSchemaType
    )
    QDRANT_AVAILABLE = True
except ImportError:
    QDRANT_AVAILABLE = False
    print("WARNING: qdrant-client not installed. Install with: pip install qdrant-client")

# Setup logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
log_level = getattr(logging, LOG_LEVEL, logging.INFO)
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(
            Path(__file__).parent.parent.parent / "data" / "chunks" / "embedding.log",
            encoding='utf-8'
        )
    ]
)
logger = logging.getLogger(__name__)
logger.setLevel(log_level)

# Paths
BASE_DIR = Path(__file__).parent.parent.parent
CHUNKS_DIR = BASE_DIR / "data" / "chunks"
CHUNKS_JSONL = CHUNKS_DIR / "all_chunks.jsonl"
CHECKPOINT_FILE = CHUNKS_DIR / ".embedding_checkpoint.json"

# Ollama configuration
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_EMBED_MODEL = "nomic-embed-text"
EMBEDDING_DIMENSION = 768  # nomic-embed-text produces 768-dimensional vectors

# Qdrant configuration
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION_NAME = "biomedical_wearables_chunks"

# Embedding parameters
# Optimized configuration to minimize 500 errors (97.5% success rate, down from 82.5%)
BATCH_SIZE = 4  # Reduced batch size for stability (tested: 4 gives best results)
MAX_RETRIES_PER_CHUNK = 10  # Increased retries - will keep retrying until success
INITIAL_RETRY_DELAY = 1.0  # Initial delay between retries (for error recovery)
MAX_RETRY_DELAY = 30.0  # Maximum delay (exponential backoff caps here)
EMBED_DELAY = 0.8  # Delay between requests (optimized: 0.8s minimizes errors to 2.5%)
BATCH_PAUSE = 0.8  # Pause between batches (gives Ollama time to stabilize)
CHECKPOINT_INTERVAL = 100  # Save checkpoint every N chunks

# Max characters sent to Ollama embeddings API (avoids "input length exceeds context length")
# nomic-embed-text limit varies; 2048 chars is safe for 512-token models
OLLAMA_EMBED_MAX_CHARS = 2048


def check_ollama_available() -> bool:
    """Check if Ollama is available and model is installed"""
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        if response.status_code == 200:
            models = response.json().get("models", [])
            model_names = [m.get("name", "") for m in models]
            # Check if model exists (with or without :latest tag)
            model_found = any(
                name == OLLAMA_EMBED_MODEL or 
                name == f"{OLLAMA_EMBED_MODEL}:latest" or
                name.startswith(f"{OLLAMA_EMBED_MODEL}:")
                for name in model_names
            )
            if model_found:
                logger.info(f"✓ Ollama available and {OLLAMA_EMBED_MODEL} model found")
                return True
            else:
                logger.warning(f"⚠️  Ollama available but {OLLAMA_EMBED_MODEL} model not found")
                logger.warning(f"   Available models: {', '.join(model_names)}")
                logger.warning(f"   Install with: ollama pull {OLLAMA_EMBED_MODEL}")
                return False
        else:
            logger.warning(f"⚠️  Ollama responded with status {response.status_code}")
            return False
    except requests.exceptions.ConnectionError:
        logger.warning(f"⚠️  Cannot connect to Ollama at {OLLAMA_BASE_URL}")
        logger.warning(f"   Make sure Ollama is running: ollama serve")
        return False
    except Exception as e:
        logger.warning(f"⚠️  Error checking Ollama: {e}")
        return False


def get_embedding_from_ollama(text: str, model: str = OLLAMA_EMBED_MODEL, max_retries: int = MAX_RETRIES_PER_CHUNK) -> Optional[List[float]]:
    """Get embedding from Ollama API with exponential backoff retries
    
    Retries until successful or max_retries is reached.
    Uses exponential backoff to avoid overwhelming the server.
    Truncates text to OLLAMA_EMBED_MAX_CHARS to avoid context length errors.
    """
    if len(text) > OLLAMA_EMBED_MAX_CHARS:
        text = text[:OLLAMA_EMBED_MAX_CHARS].rstrip() + "\n..."
    url = f"{OLLAMA_BASE_URL}/api/embeddings"
    payload = {
        "model": model,
        "prompt": text
    }
    
    for attempt in range(max_retries):
        try:
            response = requests.post(url, json=payload, timeout=60)
            if response.status_code == 200:
                result = response.json()
                embedding = result.get("embedding")
                if embedding:
                    if attempt > 0:
                        logger.debug(f"    ✓ Embedding succeeded on attempt {attempt + 1}")
                    return embedding
                else:
                    logger.warning(f"  ⚠️  Ollama API returned 200 but no embedding data")
            else:
                logger.warning(f"  ⚠️  Ollama API returned status {response.status_code}: {response.text[:100]}")
        except requests.exceptions.Timeout:
            logger.warning(f"  ⚠️  Timeout on attempt {attempt + 1}/{max_retries}")
        except Exception as e:
            logger.warning(f"  ⚠️  Error getting embedding (attempt {attempt + 1}/{max_retries}): {str(e)[:100]}")
        
        # Exponential backoff: delay increases with each retry, capped at MAX_RETRY_DELAY
        if attempt < max_retries - 1:
            delay = min(INITIAL_RETRY_DELAY * (2 ** attempt), MAX_RETRY_DELAY)
            time.sleep(delay)
    
    logger.error(f"  ✗ Failed to get embedding after {max_retries} attempts")
    return None


def get_embeddings_batch(texts: List[str], model: str = OLLAMA_EMBED_MODEL) -> List[List[float]]:
    """Get embeddings for a batch of texts
    
    Retries each chunk until successful - no chunks are skipped.
    Returns list of embeddings (all successful, never None).
    
    Uses optimized delay (EMBED_DELAY=0.8s) to minimize 500 errors to 2.5% (97.5% success rate).
    """
    embeddings = []
    for i, text in enumerate(texts):
        # Log progress
        if (i + 1) % 5 == 0 or len(texts) <= 5:  # Log every 5 chunks, or all if batch is small
            logger.info(f"    Embedding progress: {i + 1}/{len(texts)} chunks")
        
        # Keep retrying until we get a successful embedding
        embedding = None
        retry_count = 0
        while embedding is None:
            embedding = get_embedding_from_ollama(text, model, max_retries=MAX_RETRIES_PER_CHUNK)
            if embedding is None:
                retry_count += 1
                logger.warning(f"    Retrying chunk {i + 1}/{len(texts)} (batch retry #{retry_count})...")
                # Delay before retrying the entire chunk again (error recovery only)
                time.sleep(INITIAL_RETRY_DELAY * 2)
        
        embeddings.append(embedding)
        
        # Delay between requests to minimize 500 errors (optimized: 0.8s gives 97.5% success rate)
        if i < len(texts) - 1:  # Don't delay after last item
            time.sleep(EMBED_DELAY)
    
    return embeddings


def setup_qdrant_collection(client: QdrantClient, collection_name: str, vector_size: int) -> bool:
    """Create or update Qdrant collection with proper configuration"""
    try:
        # Check if collection exists
        collections = client.get_collections().collections
        collection_names = [c.name for c in collections]
        
        if collection_name in collection_names:
            logger.info(f"  Collection '{collection_name}' already exists")
            # Get collection info to check if we need to recreate
            collection_info = client.get_collection(collection_name)
            if collection_info.config.params.vectors.size != vector_size:
                logger.warning(f"  ⚠️  Vector size mismatch. Deleting and recreating collection...")
                client.delete_collection(collection_name)
                create_collection = True
            else:
                logger.info(f"  ✓ Collection configuration looks correct")
                create_collection = False
        else:
            create_collection = True
        
        if create_collection:
            logger.info(f"  Creating collection '{collection_name}' with vector size {vector_size}...")
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(
                    size=vector_size,
                    distance=Distance.COSINE,
                    hnsw_config=HnswConfigDiff(
                        m=32,
                        ef_construct=256,
                    )
                )
            )
            logger.info(f"  ✓ Collection created successfully")
            
            # Create payload indexes for efficient filtering
            logger.info(f"  Creating payload indexes...")
            payload_indexes = [
                ("collection", PayloadSchemaType.KEYWORD),
                ("year", PayloadSchemaType.INTEGER),
                ("venue", PayloadSchemaType.KEYWORD),
                ("paper_id", PayloadSchemaType.KEYWORD),
                ("section_path", PayloadSchemaType.KEYWORD),
            ]
            
            for field_name, field_type in payload_indexes:
                try:
                    client.create_payload_index(
                        collection_name=collection_name,
                        field_name=field_name,
                        field_schema=field_type
                    )
                    logger.info(f"    ✓ Index created for '{field_name}' ({field_type})")
                except Exception as e:
                    # Index might already exist - that's fine
                    error_str = str(e).lower()
                    if "already exists" in error_str or "duplicate" in error_str or "index already exists" in error_str:
                        logger.debug(f"    ⚠️  Index for '{field_name}' already exists (skipping)")
                    else:
                        logger.warning(f"    ⚠️  Error creating index for '{field_name}': {e}")
        
        return True
    
    except Exception as e:
        logger.error(f"  ✗ Error setting up Qdrant collection: {e}", exc_info=True)
        return False


def load_chunks(limit: Optional[int] = None) -> List[Dict]:
    """Load chunks from JSONL file"""
    chunks = []
    if not CHUNKS_JSONL.exists():
        logger.error(f"✗ Chunks file not found: {CHUNKS_JSONL}")
        return chunks
    
    logger.info(f"Loading chunks from {CHUNKS_JSONL}...")
    with open(CHUNKS_JSONL, 'r', encoding='utf-8') as f:
        for i, line in enumerate(f):
            if limit and i >= limit:
                break
            chunk = json.loads(line)
            chunks.append(chunk)
    
    logger.info(f"  Loaded {len(chunks)} chunks")
    return chunks


def load_checkpoint() -> Set[str]:
    """Load embedded chunk IDs from checkpoint file"""
    if not CHECKPOINT_FILE.exists():
        logger.debug("No checkpoint file found, starting fresh")
        return set()
    
    try:
        logger.debug(f"Loading checkpoint from {CHECKPOINT_FILE}")
        with open(CHECKPOINT_FILE, 'r', encoding='utf-8') as f:
            checkpoint = json.load(f)
            embedded_chunk_ids = set(checkpoint.get("embedded_chunk_ids", []))
            last_updated = checkpoint.get("updated_at", "unknown")
            logger.info(f"Loaded checkpoint: {len(embedded_chunk_ids)} chunks already embedded (last updated: {last_updated})")
            if embedded_chunk_ids:
                logger.debug(f"Sample embedded chunk IDs: {list(embedded_chunk_ids)[:3]}")
            return embedded_chunk_ids
    except Exception as e:
        logger.warning(f"Error loading checkpoint: {e}", exc_info=True)
        return set()


def save_checkpoint(embedded_chunk_ids: Set[str]):
    """Save embedding progress to checkpoint file (atomic write)"""
    try:
        checkpoint = {
            "embedded_chunk_ids": list(embedded_chunk_ids),
            "updated_at": datetime.now().isoformat(),
            "total_embedded": len(embedded_chunk_ids)
        }
        CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
        
        # Atomic write: save to temp file first, then rename
        temp_file = CHECKPOINT_FILE.with_suffix('.tmp')
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(checkpoint, f, indent=2, ensure_ascii=False)
        temp_file.replace(CHECKPOINT_FILE)
        
        logger.debug(f"Checkpoint saved: {len(embedded_chunk_ids)} chunks embedded")
    except Exception as e:
        logger.error(f"Failed to save checkpoint: {e}", exc_info=True)


def embed_and_upload_chunks(chunks: List[Dict], client: QdrantClient, collection_name: str, 
                            model_name: str = OLLAMA_EMBED_MODEL, embedded_chunk_ids: Optional[Set[str]] = None,
                            checkpoint_interval: Optional[int] = None) -> Dict:
    """Embed chunks and upload to Qdrant.
    checkpoint_interval: save checkpoint every N embedded chunks (default: CHECKPOINT_INTERVAL).
    Use 1 to save after every batch so progress is preserved if Ollama crashes.
    """
    
    # Get model version/info
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/show", 
                              params={"name": model_name}, timeout=5)
        if response.status_code == 200:
            model_info = response.json()
            model_version = model_info.get("modelfile", "").split("FROM ")[-1].split("\n")[0] if "FROM " in model_info.get("modelfile", "") else model_name
        else:
            model_version = model_name
    except:
        model_version = model_name
    
    embed_date = datetime.now().isoformat()
    
    if embedded_chunk_ids is None:
        embedded_chunk_ids = set()
    save_every = checkpoint_interval if checkpoint_interval is not None else CHECKPOINT_INTERVAL

    stats = {
        'total': len(chunks),
        'embedded': 0,
        'failed': 0,
        'skipped': 0,
    }
    
    # Convert chunk_id strings to integer IDs for Qdrant
    # We'll use a mapping to ensure consistency
    chunk_id_to_int = {}
    for chunk in chunks:
        chunk_id_str = chunk['chunk_id']
        chunk_id_int = abs(hash(chunk_id_str)) % (2**63 - 1)
        chunk_id_to_int[chunk_id_str] = chunk_id_int
    
    # Check existing points in Qdrant as well (in case checkpoint is out of sync)
    existing_qdrant_ids = set()
    try:
        scroll_result = client.scroll(
            collection_name=collection_name,
            limit=10000,  # Get first batch to check
            with_payload=False,
            with_vectors=False
        )
        existing_qdrant_ids = {point.id for point in scroll_result[0]}
        if existing_qdrant_ids:
            logger.info(f"  Found {len(existing_qdrant_ids)} existing points in Qdrant collection")
    except Exception as e:
        logger.warning(f"  Could not check existing points in Qdrant: {e}")
    
    # Process chunks in batches
    logger.info(f"\nEmbedding and uploading chunks...")
    total_batches = (len(chunks) + BATCH_SIZE - 1) // BATCH_SIZE
    
    for batch_idx in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[batch_idx:batch_idx + BATCH_SIZE]
        batch_num = (batch_idx // BATCH_SIZE) + 1
        
        logger.info(f"\n  Batch {batch_num}/{total_batches} ({len(batch)} chunks)")
        
        # Pause between batches to give Ollama time to stabilize (optimized: 0.8s)
        if batch_num > 1:  # Don't pause before first batch
            logger.debug(f"    Pausing {BATCH_PAUSE}s between batches...")
            time.sleep(BATCH_PAUSE)
        
        # Filter out chunks that already exist (either in checkpoint or Qdrant)
        batch_to_embed = []
        batch_chunk_ids = []
        
        for chunk in batch:
            chunk_id_str = chunk['chunk_id']
            chunk_id_int = chunk_id_to_int[chunk_id_str]
            
            # Skip if already embedded (checkpoint) or exists in Qdrant
            if chunk_id_str in embedded_chunk_ids or chunk_id_int in existing_qdrant_ids:
                stats['skipped'] += 1
                continue
            
            batch_to_embed.append(chunk)
            batch_chunk_ids.append(chunk_id_str)
        
        if not batch_to_embed:
            logger.info(f"    All chunks in batch already exist, skipping...")
            continue
        
        # Get embeddings - this will retry until all succeed
        texts = [chunk['text'] for chunk in batch_to_embed]
        logger.info(f"    Getting embeddings from Ollama (will retry until all succeed)...")
        embeddings = get_embeddings_batch(texts, model_name)
        
        # All embeddings should be successful at this point (get_embeddings_batch retries until success)
        # Prepare points for Qdrant
        points = []
        successfully_embedded_ids = []
        for chunk, embedding, chunk_id_str in zip(batch_to_embed, embeddings, batch_chunk_ids):
            # Embedding should never be None here, but add a safety check
            if embedding is None:
                logger.error(f"    CRITICAL: Got None embedding for {chunk_id_str[:50]}... after retries - this shouldn't happen!")
                stats['failed'] += 1
                continue
            
            chunk_id_int = chunk_id_to_int[chunk_id_str]
            
            # Prepare payload (metadata)
            payload = {
                'chunk_id': chunk_id_str,
                'paper_id': chunk.get('paper_id', ''),
                'collection': chunk.get('collection', ''),
                'title': chunk.get('title', ''),
                'year': chunk.get('year'),
                'venue': chunk.get('venue', ''),
                'doi': chunk.get('doi', ''),
                'pmid': chunk.get('pmid', ''),
                'keywords': chunk.get('keywords', ''),
                'section_path': chunk.get('section_path', ''),
                'text': chunk.get('text', ''),
                'token_count': chunk.get('token_count', 0),
                'fig_table_refs': chunk.get('fig_table_refs'),
                'embed_model': model_name,
                'embed_model_version': model_version,
                'embed_date': embed_date,
            }
            
            points.append(PointStruct(
                id=chunk_id_int,
                vector=embedding,
                payload=payload
            ))
            successfully_embedded_ids.append(chunk_id_str)
        
        # Upload to Qdrant
        if points:
            try:
                client.upsert(
                    collection_name=collection_name,
                    points=points
                )
                stats['embedded'] += len(points)
                logger.info(f"    ✓ Uploaded {len(points)} points to Qdrant (all chunks in batch succeeded)")
                
                # Update checkpoint with successfully embedded chunk IDs
                embedded_chunk_ids.update(successfully_embedded_ids)
                
                # Save checkpoint periodically (or after every batch if save_every == 1)
                if stats['embedded'] % save_every == 0:
                    save_checkpoint(embedded_chunk_ids)
                    logger.info(f"    Checkpoint saved ({stats['embedded']} chunks so far)")
            except Exception as e:
                logger.error(f"    ✗ Error uploading points to Qdrant: {e}", exc_info=True)
                # Don't add to checkpoint - they'll be retried on resume
                # This is a Qdrant upload error, not an embedding error, so embeddings were successful
                stats['failed'] += len(points)
    
    # Final checkpoint save
    save_checkpoint(embedded_chunk_ids)
    
    return stats


class EmbeddingPipeline:
    """Main embedding pipeline class with checkpoint/resume support"""
    
    def __init__(self):
        self.embedded_chunk_ids: Set[str] = set()
        self.should_save_checkpoint = True
        
        # Load checkpoint
        self.embedded_chunk_ids = load_checkpoint()
        
        # Setup signal handlers for graceful shutdown
        if hasattr(signal, 'SIGINT'):
            signal.signal(signal.SIGINT, self._signal_handler)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, self._signal_handler)
    
    def _signal_handler(self, signum, frame):
        """Handle interrupt signals gracefully"""
        logger.info(f"\nReceived signal {signum}. Saving checkpoint and exiting gracefully...")
        save_checkpoint(self.embedded_chunk_ids)
        logger.info("Checkpoint saved. You can resume by running the script again.")
        sys.exit(0)
    
    def run(self):
        """Run the embedding pipeline"""
        logger.info("="*80)
        logger.info("Embedding Pipeline: Ollama + nomic-embed-text → Qdrant")
        logger.info(f"Checkpoint file: {CHECKPOINT_FILE}")
        logger.info("="*80)
        
        try:
            # Check Ollama
            logger.info("\n1. Checking Ollama...")
            if not check_ollama_available():
                logger.error("\n✗ Ollama not available. Please:")
                logger.error(f"  1. Start Ollama: ollama serve")
                logger.error(f"  2. Pull model: ollama pull {OLLAMA_EMBED_MODEL}")
                return
            
            # Check Qdrant
            logger.info("\n2. Checking Qdrant...")
            if not QDRANT_AVAILABLE:
                logger.error("\n✗ qdrant-client not available. Install with:")
                logger.error("  pip install qdrant-client")
                return
            
            try:
                client = QdrantClient(url=QDRANT_URL, timeout=10)
                # Test connection
                client.get_collections()
                logger.info(f"  ✓ Connected to Qdrant at {QDRANT_URL}")
            except Exception as e:
                logger.error(f"  ✗ Cannot connect to Qdrant at {QDRANT_URL}: {e}")
                logger.error(f"   Make sure Qdrant is running:")
                logger.error(f"   docker run -p 6333:6333 qdrant/qdrant")
                return
            
            # Setup collection
            logger.info(f"\n3. Setting up Qdrant collection...")
            if not setup_qdrant_collection(client, QDRANT_COLLECTION_NAME, EMBEDDING_DIMENSION):
                logger.error("\n✗ Failed to setup collection")
                return
            
            # Load chunks
            logger.info(f"\n4. Loading chunks...")
            chunks = load_chunks()
            if not chunks:
                logger.error("\n✗ No chunks to embed")
                return
            
            # Embed and upload
            logger.info(f"\n5. Embedding and uploading chunks...")
            stats = embed_and_upload_chunks(
                chunks, 
                client, 
                QDRANT_COLLECTION_NAME,
                embedded_chunk_ids=self.embedded_chunk_ids
            )
    
            # Summary
            logger.info(f"\n{'='*80}")
            logger.info("Embedding Summary")
            logger.info("="*80)
            logger.info(f"Total chunks: {stats['total']}")
            logger.info(f"  ✓ Embedded: {stats['embedded']}")
            logger.info(f"  ⚠️  Skipped (already exist): {stats['skipped']}")
            logger.info(f"  ✗ Failed: {stats['failed']}")
            
            # Verify collection
            try:
                collection_info = client.get_collection(QDRANT_COLLECTION_NAME)
                logger.info(f"\nCollection Info:")
                logger.info(f"  Points count: {collection_info.points_count}")
                logger.info(f"  Vector size: {collection_info.config.params.vectors.size}")
                logger.info(f"  Distance: {collection_info.config.params.vectors.distance}")
            except Exception as e:
                logger.warning(f"\n⚠️  Could not get collection info: {e}")
            
            logger.info("="*80)
            
        except KeyboardInterrupt:
            logger.info("\nInterrupted by user. Checkpoint saved.")
            save_checkpoint(self.embedded_chunk_ids)
        except Exception as e:
            logger.error(f"Error during embedding: {e}", exc_info=True)
            save_checkpoint(self.embedded_chunk_ids)
            raise


def main():
    """Main entry point"""
    pipeline = EmbeddingPipeline()
    pipeline.run()


if __name__ == "__main__":
    main()
