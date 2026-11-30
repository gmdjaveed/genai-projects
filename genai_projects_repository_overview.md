# genai-projects

A single workspace repository in PyCharm (`Python 3.13.17`) for building and experimenting with local GenAI applications before moving into API-driven LLM systems, RAG, Java/Spring AI, and AWS.

## Current Structure

```text
genai-projects/
├── .gitignore
├── 01_text_summarizer/
│   └── app.py                  # Local text summarizer using DistilBART + Gradio
└── 02_youtube_summarizer/
    ├── app.py                  # Fetches English captions & summarizes chunks locally
    └── requirements.txt        # Project-specific dependencies
```

## Starter Projects

1. **`01_text_summarizer`:** Summarizes pasted text on CPU using `sshleifer/distilbart-cnn-12-6` via `AutoTokenizer` and `AutoModelForSeq2SeqLM` (compatible with Hugging Face `transformers` v5) with a Gradio UI.
2. **`02_youtube_summarizer`:** Extracts a YouTube video ID, fetches English captions via `youtube-transcript-api`, splits long transcripts into manageable chunks, summarizes them locally with DistilBART, and displays the result in Gradio.

## Local Setup & Run

From `genai-projects` with the virtual environment (`.venv`) active:

```powershell
python -m pip install --upgrade pip
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install transformers gradio
pip install -r 02_youtube_summarizer\requirements.txt
```

Run either app locally:

```powershell
python 01_text_summarizer\app.py
python 02_youtube_summarizer\app.py
```

## Direction

Keep quick experiments organized here locally, and later graduate standalone or production-oriented builds—such as RAG pipelines, Java/Spring AI services, or AWS deployments—into dedicated folders or separate repositories as needed.