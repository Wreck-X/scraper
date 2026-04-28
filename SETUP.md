# Setup

## Prereqs
- Python 3.11+
- Node.js 18+ (for `npx @playwright/mcp`)
- ~6 GB free disk + a GPU with ≥8 GB VRAM (or 16 GB RAM for CPU mode)
- [Ollama](https://ollama.com) running locally

## Install

### 1. Ollama + Qwen
If you don't have Ollama yet, the easy path is the official installer:
```bash
curl -fsSL https://ollama.com/install.sh | sh
```
Or, for a userspace install (no sudo):
```bash
mkdir -p ~/.local/share/ollama ~/.local/bin
curl -fSL -o /tmp/ollama.tar.zst \
  https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst
tar --use-compress-program=unzstd -xf /tmp/ollama.tar.zst -C ~/.local/share/ollama
ln -sf ~/.local/share/ollama/bin/ollama ~/.local/bin/ollama
export PATH="$HOME/.local/bin:$PATH"
```

Start the server (leave it running) and pull the model:
```bash
ollama serve &           # leave this running in another terminal
ollama pull qwen3:8b     # ~5.2 GB, supports native tool calling
```

### 2. Python deps
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
npx -y playwright install chromium
```

## Run
All 9 grade levels:
```bash
python scraper.py
```

One level only:
```bash
python scraper.py grade-10
python scraper.py college-year-3-junior
```

Override the model or endpoint:
```bash
QWEN_MODEL=qwen3:14b OLLAMA_BASE_URL=http://127.0.0.1:11434/v1 python scraper.py
```

## Output
- `downloads/<grade-level>/<subject>/<type>__<title>__<hash>.<ext>`
- `state.json` — dedup index, per-level/per-format counts, source URLs

## Tuning
Edit `config.py`:
- `TARGET_PER_LEVEL` — how many files per grade level
- `MAX_TURNS_PER_LEVEL` — agent turn budget per level
- `SOURCE_HINTS` — seed URLs the agent starts from
- `ASSIGNMENT_TYPES` / `FILE_FORMATS` — diversity dimensions
