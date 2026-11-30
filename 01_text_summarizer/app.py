import gradio as gr
import torch
from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

MODEL_NAME = "sshleifer/distilbart-cnn-12-6"

tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForSeq2SeqLM.from_pretrained(MODEL_NAME)
model.to("cpu")
model.eval()


def summarize_text(text: str, min_tokens: int, max_tokens: int) -> str:
    cleaned = text.strip()
    if not cleaned:
        return "Please enter some text to summarize."
    if max_tokens <= min_tokens:
        max_tokens = min_tokens + 20

    inputs = tokenizer(cleaned, return_tensors="pt", truncation=True, max_length=1024)
    with torch.no_grad():
        summary_ids = model.generate(
            **inputs,
            min_new_tokens=min_tokens,
            max_new_tokens=max_tokens,
            num_beams=2,
            no_repeat_ngram_size=3,
            early_stopping=True,
        )

    return tokenizer.decode(summary_ids[0], skip_special_tokens=True)


demo = gr.Interface(
    fn=summarize_text,
    inputs=[
        gr.Textbox(label="Input Text", lines=8, placeholder="Paste an article or notes here..."),
        gr.Slider(minimum=10, maximum=100, value=25, step=5, label="Min New Tokens"),
        gr.Slider(minimum=30, maximum=250, value=120, step=10, label="Max New Tokens"),
    ],
    outputs=gr.Textbox(label="Summary", lines=5),
    title="Local Text Summarizer",
    description="Summarize text locally on CPU using DistilBART + Gradio.",
)

if __name__ == "__main__":
    demo.launch()