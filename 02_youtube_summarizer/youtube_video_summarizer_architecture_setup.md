# 02_youtube_summarizer — Architecture & Setup Guide

A local Python + Gradio application that fetches English captions from a YouTube video, splits long transcripts into manageable chunks, and summarizes them on CPU using Hugging Face `transformers` (`sshleifer/distilbart-cnn-12-6`).

---

## Architecture & Data Flow

```text
YouTube URL / Video ID
        │
        ▼
Extract Video ID (handles watch?v=, youtu.be/, shorts/, or raw ID)
        │
        ▼
youtube-transcript-api (.fetch()) ──► Join caption snippets into text
        │
        ▼
Chunk transcript into ~1,800-char segments (keeps DistilBART within token limits)
        │
        ▼
Summarize each chunk via AutoModelForSeq2SeqLM + beam search
        │
        ▼
Combine chunk summaries (and do a final pass if multiple chunks) ──► Gradio UI
```

### How Each Stage Works
1. **Extract Video ID:** Parses standard watch URLs (`youtube.com/watch?v=...`), short links (`youtu.be/...`), Shorts URLs, or a raw 11-character video ID.
2. **Fetch Transcript (`youtube-transcript-api` v1.x):** Calls `YouTubeTranscriptApi().fetch(video_id, languages=["en"])` to retrieve caption snippets and joins them into clean continuous text.
3. **Chunk Transcript (~1,800 characters):** Splits long transcripts on word boundaries so each chunk stays safely inside DistilBART's `1024`-token input limit.
4. **Chunk Summarization:** Runs `AutoTokenizer` + `AutoModelForSeq2SeqLM` (`sshleifer/distilbart-cnn-12-6`) on CPU using beam search (`num_beams=2`) and n-gram repetition blocking (`no_repeat_ngram_size=3`).
5. **Final Consolidation Pass:** If the transcript required multiple chunks, combines the individual chunk summaries and runs one final summarization pass before returning the result to the Gradio interface.

---

## Project Setup

### 1. Project Structure
```text
genai-projects/
├── .venv/
├── 01_text_summarizer/
└── 02_youtube_summarizer/
    ├── requirements.txt
    └── app.py
```

### 2. `02_youtube_summarizer/requirements.txt`
```text
transformers
gradio
youtube-transcript-api
```

### 3. Install Dependencies
From `C:\AppsData\PhythonWorkspace\genai-projects` with `(.venv)` active:
```powershell
pip install -r 02_youtube_summarizer\requirements.txt
```

### 4. `02_youtube_summarizer/app.py`
```python
import re
from urllib.parse import parse_qs, urlparse

import gradio as gr
import torch
from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
from youtube_transcript_api import YouTubeTranscriptApi

MODEL_NAME = "sshleifer/distilbart-cnn-12-6"

tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForSeq2SeqLM.from_pretrained(MODEL_NAME)
model.to("cpu")
model.eval()

transcript_api = YouTubeTranscriptApi()


def extract_video_id(url_or_id: str) -> str | None:
    value = url_or_id.strip()
    if not value:
        return None

    # Already looks like a standard 11-char YouTube video ID
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value

    parsed = urlparse(value)
    host = parsed.netloc.lower()

    if "youtu.be" in host:
        video_id = parsed.path.lstrip("/").split("/")[0]
        return video_id if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else None

    if "youtube.com" in host:
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [None])[0]
            return video_id if video_id and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else None
        for prefix in ("/shorts/", "/embed/", "/v/"):
            if parsed.path.startswith(prefix):
                video_id = parsed.path[len(prefix):].split("/")[0]
                return video_id if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else None

    return None


def fetch_transcript_text(video_id: str) -> str:
    fetched = transcript_api.fetch(video_id, languages=["en"])
    lines = [snippet.text.strip() for snippet in fetched if snippet.text and snippet.text.strip()]
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def chunk_text(text: str, max_chars: int = 1800) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for word in words:
        extra = len(word) + (1 if current else 0)
        if current and current_len + extra > max_chars:
            chunks.append(" ".join(current))
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += extra

    if current:
        chunks.append(" ".join(current))

    return chunks


def generate_summary_pass(text: str, min_tokens: int, max_tokens: int) -> str:
    if max_tokens <= min_tokens:
        max_tokens = min_tokens + 20

    inputs = tokenizer(text, return_tensors="pt", truncation=True, max_length=1024)
    with torch.no_grad():
        summary_ids = model.generate(
            **inputs,
            min_new_tokens=min_tokens,
            max_new_tokens=max_tokens,
            num_beams=2,
            no_repeat_ngram_size=3,
            early_stopping=True,
        )
    return tokenizer.decode(summary_ids[0], skip_special_tokens=True).strip()


def summarize_youtube(url_or_id: str, min_tokens: int, max_tokens: int) -> str:
    video_id = extract_video_id(url_or_id)
    if not video_id:
        return "Please enter a valid YouTube URL (watch, youtu.be, or shorts) or 11-character video ID."

    try:
        transcript = fetch_transcript_text(video_id)
    except Exception as exc:
        return (
            f"Could not fetch transcript for video '{video_id}'. "
            f"Captions may be disabled or unavailable. Details: {exc}"
        )

    if not transcript:
        return "Transcript was empty for this video."

    chunks = chunk_text(transcript, max_chars=1800)
    per_chunk_max = max(40, min(max_tokens, 110))
    per_chunk_min = min(min_tokens, max(10, per_chunk_max - 20))

    chunk_summaries = [
        generate_summary_pass(chunk, per_chunk_min, per_chunk_max) for chunk in chunks
    ]

    if len(chunk_summaries) == 1:
        return chunk_summaries[0]

    combined = "\n\n".join(chunk_summaries)
    return generate_summary_pass(combined, min_tokens, max_tokens)


demo = gr.Interface(
    fn=summarize_youtube,
    inputs=[
        gr.Textbox(
            label="YouTube URL or Video ID",
            lines=1,
            placeholder="https://www.youtube.com/watch?v=... or youtu.be/...",
        ),
        gr.Slider(minimum=10, maximum=100, value=25, step=5, label="Min New Tokens"),
        gr.Slider(minimum=30, maximum=220, value=120, step=10, label="Max New Tokens"),
    ],
    outputs=gr.Textbox(label="Video Summary", lines=8),
    title="Local YouTube Video Summarizer",
    description="Fetch English captions from a YouTube video and summarize them locally on CPU with DistilBART + Gradio.",
)

if __name__ == "__main__":
    demo.launch()
```

### 5. Run Locally
```powershell
python 02_youtube_summarizer\app.py
```