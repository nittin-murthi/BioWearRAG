#!/usr/bin/env bash
# Run overnight: (1) chunk + index all papers, (2) embed all datasheet chunks.
# Usage: ./scripts/index_full_overnight.sh
# Or:    bash scripts/index_full_overnight.sh
# Logs to data/chunks/index_full_overnight.log

set -e
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"
LOG="$REPO_ROOT/data/chunks/index_full_overnight.log"
mkdir -p "$(dirname "$LOG")"

# Activate venv
source "$REPO_ROOT/.venv/bin/activate"

echo "=== Full index overnight started at $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" | tee -a "$LOG"

echo "" | tee -a "$LOG"
echo "[1/2] Chunk and index all papers (parsed_tei -> Qdrant)..." | tee -a "$LOG"
echo "      This may take several hours. Progress is printed below." | tee -a "$LOG"
echo "" | tee -a "$LOG"
python src/index/chunk_and_index_paper_corpus.py 2>&1 | tee -a "$LOG"
echo "" | tee -a "$LOG"
echo "  --> Papers step finished at $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"

echo "" | tee -a "$LOG"
echo "[2/2] Embed all datasheet chunks (no limit, ~27k chunks)..." | tee -a "$LOG"
echo "      Batches of 4; progress logged every batch." | tee -a "$LOG"
echo "" | tee -a "$LOG"
# No DATASHEET_EMBED_LIMIT = full 27k+ chunks
python src/index/embed_datasheet_chunks.py 2>&1 | tee -a "$LOG"
echo "" | tee -a "$LOG"
echo "  --> Datasheets step finished at $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"

echo "" | tee -a "$LOG"
echo "=== Full index overnight finished at $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" | tee -a "$LOG"
