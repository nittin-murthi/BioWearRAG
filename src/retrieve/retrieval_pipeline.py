"""
Two-Stage Retrieval Pipeline with Query Routing

Features:
1. Query routing: Routes queries to 1-2 collections based on keywords
2. Dense retrieval: Top-K search from Qdrant (default: top_k=40)
3. Reranking: Cross-encoder reranker to get top 8-12 results
4. Rich metadata: Returns chunks with full metadata for context

Usage:
    from src.pipelines.retrieval_pipeline import RetrievalPipeline
    
    pipeline = RetrievalPipeline()
    results = pipeline.retrieve("What are the best materials for hydrogel sensors?")
"""
from __future__ import annotations

import os
import re
from typing import List, Dict, Optional, Tuple
from pathlib import Path
import logging

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Filter, FieldCondition, MatchAny
    QDRANT_AVAILABLE = True
except ImportError:
    QDRANT_AVAILABLE = False

try:
    from sentence_transformers import CrossEncoder
    RERANKER_AVAILABLE = True
except ImportError:
    RERANKER_AVAILABLE = False

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Qdrant configuration
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION_NAME = "biomedical_wearables_chunks"

# Retrieval parameters
DENSE_TOP_K = 40  # Initial retrieval from Qdrant
RERANK_TOP_K = 10  # Final results after reranking (8-12 range, using 10 as middle)
RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"  # Fast, good reranker

# Module-level reranker cache so design pipeline phases share one load
_cached_reranker = None
_cached_reranker_model: Optional[str] = None

# Collection routing keywords
COLLECTION_KEYWORDS = {
    "materials_polymers": [
        "adhesion", "hydrogel", "elastomer", "encapsulation", "polymer",
        "silicone", "PDMS", "polyurethane", "conductive ink", "ink",
        "material", "substrate", "flexible", "stretchable", "biocompatible material"
    ],
    "biocompatibility_skin": [
        "adhesion", "skin", "irritation", "ISO", "biocompatibility",
        "cytotoxicity", "allergy", "contact", "dermatitis", "patch test",
        "comfort", "wearable", "body", "tissue", "biocompatible"
    ],
    "power_wireless": [
        "BLE", "bluetooth", "duty cycle", "battery", "NFC", "energy harvesting",
        "wireless", "power", "charging", "battery life", "energy",
        "low power", "power management", "battery safety"
    ],
    "signal_processing_ml": [
        "Kalman", "filter", "fusion", "CNN", "machine learning", "ML",
        "signal processing", "feature extraction", "classification",
        "neural network", "deep learning", "algorithm", "filtering",
        "denoising", "preprocessing"
    ],
    "wearable_sensors": [
        "sensor", "IMU", "ECG", "EMG", "FSR", "PPG", "sweat", "biosensor",
        "accelerometer", "gyroscope", "heart rate", "motion", "vital signs"
    ],
    "fabrication_methods": [
        "printing", "casting", "laser cutting", "microfluidics", "etching",
        "3D printing", "inkjet", "screen printing", "molding", "fabrication",
        "manufacturing", "process", "technique"
    ],
    "clinical_studies": [
        "clinical", "study", "patient", "trial", "ophthalmology", "eye",
        "medical", "diagnosis", "treatment", "disease"
    ],
}

# Collection combinations for routing
COLLECTION_ROUTES = {
    "materials": ["materials_polymers", "biocompatibility_skin"],
    "power": ["power_wireless"],
    "signal": ["signal_processing_ml"],
    "sensors": ["wearable_sensors"],
    "fabrication": ["fabrication_methods"],
    "clinical": ["clinical_studies"],
}


class QueryRouter:
    """Routes queries to relevant collections based on keywords"""
    
    def __init__(self):
        self.keywords = COLLECTION_KEYWORDS
        self.routes = COLLECTION_ROUTES
    
    def route_query(self, query: str) -> List[str]:
        """
        Route query to 1-2 collections based on keywords
        
        Returns list of collection names to search
        """
        query_lower = query.lower()
        
        # Count keyword matches per collection
        collection_scores = {}
        for collection, keywords in self.keywords.items():
            score = sum(1 for keyword in keywords if keyword.lower() in query_lower)
            if score > 0:
                collection_scores[collection] = score
        
        if not collection_scores:
            # No keywords matched - return all collections (or most common)
            logger.info("  No specific keywords found, searching all collections")
            return list(self.keywords.keys())
        
        # Sort by score (descending)
        sorted_collections = sorted(collection_scores.items(), key=lambda x: x[1], reverse=True)
        
        # Get top 1-2 collections
        top_collections = sorted_collections[:2]
        
        # Route to specific collections or combinations
        route_names = [col for col, score in top_collections]
        
        # Check for special combinations
        if any("material" in query_lower or "polymer" in query_lower or "hydrogel" in query_lower for _ in [1]):
            if "materials_polymers" in route_names or "biocompatibility_skin" in route_names:
                route_names = ["materials_polymers", "biocompatibility_skin"]
        
        if any("power" in query_lower or "battery" in query_lower or "BLE" in query_lower for _ in [1]):
            if "power_wireless" in route_names:
                route_names = ["power_wireless"]
        
        if any("signal" in query_lower or "filter" in query_lower or "ML" in query_lower for _ in [1]):
            if "signal_processing_ml" in route_names:
                route_names = ["signal_processing_ml"]
        
        # Limit to 2 collections max
        route_names = route_names[:2]
        
        logger.info(f"  Query routed to collections: {route_names}")
        return route_names


class RetrievalPipeline:
    """Two-stage retrieval pipeline with query routing"""
    
    def __init__(
        self,
        qdrant_url: str = QDRANT_URL,
        collection_name: str = QDRANT_COLLECTION_NAME,
        dense_top_k: int = DENSE_TOP_K,
        rerank_top_k: int = RERANK_TOP_K,
        reranker_model: str = RERANKER_MODEL
    ):
        """Initialize retrieval pipeline"""
        if not QDRANT_AVAILABLE:
            raise ImportError("qdrant-client not installed. Install with: pip install qdrant-client")
        
        self.collection_name = collection_name
        self.dense_top_k = dense_top_k
        self.rerank_top_k = rerank_top_k
        
        # Initialize Qdrant client
        logger.info(f"Connecting to Qdrant at {qdrant_url}...")
        self.client = QdrantClient(url=qdrant_url, timeout=10)
        logger.info("✓ Connected to Qdrant")
        
        # Initialize query router
        self.router = QueryRouter()
        
        # Use shared reranker cache so design pipeline (1b, 2a, 2b) loads model once
        global _cached_reranker, _cached_reranker_model
        if RERANKER_AVAILABLE:
            if _cached_reranker is not None and _cached_reranker_model == reranker_model:
                self.reranker = _cached_reranker
                logger.debug("Using cached reranker")
            else:
                logger.info(f"Loading reranker model: {reranker_model}...")
                _cached_reranker = CrossEncoder(reranker_model)
                _cached_reranker_model = reranker_model
                self.reranker = _cached_reranker
                logger.info("✓ Reranker loaded")
        else:
            logger.warning("sentence-transformers not available. Reranking disabled.")
            logger.warning("Install with: pip install sentence-transformers")
            self.reranker = None
    
    def _create_collection_filter(self, collections: List[str]) -> Optional[Filter]:
        """Create Qdrant filter for specific collections"""
        if not collections:
            return None
        
        # Use MatchAny for OR condition - any of the collections
        return Filter(
            must=[
                FieldCondition(
                    key="collection",
                    match=MatchAny(any=collections)
                )
            ]
        )
    
    def dense_retrieve(
        self,
        query: str,
        collections: Optional[List[str]] = None,
        top_k: Optional[int] = None
    ) -> List[Dict]:
        """
        Stage 1: Dense retrieval from Qdrant
        
        Args:
            query: Search query
            collections: Optional list of collections to filter (if None, uses query routing)
            top_k: Number of results to retrieve (default: self.dense_top_k)
        
        Returns:
            List of chunk dictionaries with scores
        """
        if top_k is None:
            top_k = self.dense_top_k
        
        # Get query embedding using Ollama (same model as indexing)
        query_embedding = self._get_query_embedding(query)
        if query_embedding is None:
            logger.error("Failed to get query embedding")
            return []
        
        # Route query if collections not specified
        if collections is None:
            collections = self.router.route_query(query)
        
        # Create filter for collections
        collection_filter = self._create_collection_filter(collections) if collections else None
        
        # Search Qdrant using query_points method
        logger.info(f"  Dense retrieval: searching {top_k} results from collections: {collections or 'all'}")
        try:
            query_response = self.client.query_points(
                collection_name=self.collection_name,
                query=query_embedding,  # Pass list directly, not wrapped in Vector
                query_filter=collection_filter,
                limit=top_k,
                with_payload=True,
                with_vectors=False  # Don't need vectors for reranking (we'll use text)
            )
        except Exception as e:
            logger.warning(f"  Qdrant query failed (collection may not exist or be empty): {e}. Returning no results.")
            return []

        # Format results
        results = []
        for point in query_response.points:
            payload = point.payload or {}
            results.append({
                'chunk_id': payload.get('chunk_id', ''),
                'text': payload.get('text', ''),
                'score': point.score,
                'collection': payload.get('collection', ''),
                'paper_id': payload.get('paper_id', ''),
                'title': payload.get('title', ''),
                'year': payload.get('year'),
                'venue': payload.get('venue', ''),
                'section_path': payload.get('section_path', ''),
                'doi': payload.get('doi', ''),
                'keywords': payload.get('keywords', ''),
            })
        
        logger.info(f"  ✓ Retrieved {len(results)} chunks")
        return results
    
    def rerank(
        self,
        query: str,
        chunks: List[Dict],
        top_k: Optional[int] = None
    ) -> List[Dict]:
        """
        Stage 2: Rerank chunks using cross-encoder
        
        Args:
            query: Search query
            chunks: List of chunks from dense retrieval
            top_k: Number of results to return (default: self.rerank_top_k)
        
        Returns:
            Reranked list of chunks with rerank scores
        """
        if top_k is None:
            top_k = self.rerank_top_k
        
        if not chunks:
            return []
        
        if self.reranker is None:
            logger.warning("Reranker not available, returning original results")
            return chunks[:top_k]
        
        logger.info(f"  Reranking {len(chunks)} chunks to top {top_k}...")
        
        # Prepare query-chunk pairs for reranker
        pairs = [[query, chunk['text']] for chunk in chunks]
        
        # Get rerank scores
        rerank_scores = self.reranker.predict(pairs)
        
        # Combine with original chunks and scores
        reranked = []
        for chunk, rerank_score in zip(chunks, rerank_scores):
            chunk['rerank_score'] = float(rerank_score)
            reranked.append(chunk)
        
        # Sort by rerank score (descending)
        reranked.sort(key=lambda x: x['rerank_score'], reverse=True)
        
        # Return top_k
        final_results = reranked[:top_k]
        logger.info(f"  ✓ Reranked to {len(final_results)} chunks")
        
        return final_results
    
    def retrieve(
        self,
        query: str,
        collections: Optional[List[str]] = None,
        dense_top_k: Optional[int] = None,
        rerank_top_k: Optional[int] = None
    ) -> List[Dict]:
        """
        Full two-stage retrieval pipeline
        
        Args:
            query: Search query
            collections: Optional list of collections to search (if None, uses query routing)
            dense_top_k: Optional override for dense retrieval (default: self.dense_top_k)
            rerank_top_k: Optional override for reranking (default: self.rerank_top_k)
        
        Returns:
            List of reranked chunk dictionaries with metadata
        """
        logger.info(f"\n{'='*80}")
        logger.info(f"Query: {query}")
        logger.info(f"{'='*80}")
        
        # Stage 1: Dense retrieval
        dense_results = self.dense_retrieve(query, collections=collections, top_k=dense_top_k)
        
        if not dense_results:
            logger.warning("No results from dense retrieval")
            return []
        
        # Stage 2: Reranking
        reranked_results = self.rerank(query, dense_results, top_k=rerank_top_k)
        
        logger.info(f"\n✓ Retrieval complete: {len(reranked_results)} final results")
        return reranked_results
    
    def _get_query_embedding(self, query: str) -> Optional[List[float]]:
        """
        Get embedding for query using Ollama (same model as indexing)
        
        Uses the same nomic-embed-text model that was used for indexing
        """
        import requests
        import time
        
        OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        OLLAMA_EMBED_MODEL = "nomic-embed-text"
        
        url = f"{OLLAMA_BASE_URL}/api/embeddings"
        payload = {"model": OLLAMA_EMBED_MODEL, "prompt": query}
        
        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = requests.post(url, json=payload, timeout=30)
                if response.status_code == 200:
                    result = response.json()
                    embedding = result.get("embedding")
                    if embedding:
                        return embedding
                    else:
                        logger.warning(f"Ollama API returned 200 but no embedding data (attempt {attempt + 1})")
                else:
                    logger.warning(f"Ollama API returned status {response.status_code} (attempt {attempt + 1})")
            except Exception as e:
                logger.warning(f"Error getting query embedding (attempt {attempt + 1}): {e}")
            
            if attempt < max_retries - 1:
                time.sleep(0.5 * (attempt + 1))  # Exponential backoff
        
        return None


def main():
    """Example usage"""
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python retrieval_pipeline.py <query>")
        print("\nExample:")
        print('  python retrieval_pipeline.py "What are the best materials for hydrogel sensors?"')
        sys.exit(1)
    
    query = " ".join(sys.argv[1:])
    
    # Initialize pipeline
    pipeline = RetrievalPipeline()
    
    # Retrieve
    results = pipeline.retrieve(query)
    
    # Print results
    print(f"\n{'='*80}")
    print(f"Results ({len(results)} chunks):")
    print(f"{'='*80}\n")
    
    for i, result in enumerate(results, 1):
        print(f"Result {i} (rerank_score: {result.get('rerank_score', 'N/A'):.4f})")
        print(f"  Collection: {result.get('collection', 'N/A')}")
        print(f"  Paper: {result.get('title', 'N/A')} ({result.get('year', 'N/A')})")
        print(f"  Section: {result.get('section_path', 'N/A')}")
        print(f"  Text preview: {result.get('text', '')[:200]}...")
        print()


if __name__ == "__main__":
    main()
