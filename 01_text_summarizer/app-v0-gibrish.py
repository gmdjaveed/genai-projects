import gradio as gr
from transformers import pipeline

# Transformers v5 removed the "summarization" pipeline task in favor of "text-generation"
summarizer = pipeline(
    "text-generation",
    model="sshleifer/distilbart-cnn-12-6",
    device=-1,
)


def summarize_text(text: str, min_words: int, max_words: int) -> str:
    cleaned = text.strip()
    if not cleaned:
        return "Please enter some text to summarize."
    if max_words <= min_words:
        max_words = min_words + 20

    result = summarizer(
        cleaned,
        min_new_tokens=min_words,
        max_new_tokens=max_words,
        do_sample=False,
    )
    return result[0]["generated_text"]


demo = gr.Interface(
    fn=summarize_text,
    inputs=[
        gr.Textbox(label="Input Text", lines=8, placeholder="Paste an article or notes here..."),
        gr.Slider(minimum=10, maximum=100, value=25, step=5, label="Min New Tokens"),
        gr.Slider(minimum=30, maximum=250, value=120, step=10, label="Max New Tokens"),
    ],
    outputs=gr.Textbox(label="Summary", lines=5),
    title="Local Text Summarizer",
    description="Summarize text locally on CPU using Hugging Face Transformers (v5) + Gradio.",
)

if __name__ == "__main__":
    demo.launch()