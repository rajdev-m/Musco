FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-tts.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Optional Bengali TTS: docker build --build-arg WITH_TTS=true .
ARG WITH_TTS=false
RUN if [ "$WITH_TTS" = "true" ]; then \
      pip install --no-cache-dir -r requirements-tts.txt && \
      python -c "from transformers import AutoTokenizer, VitsModel; n='facebook/mms-tts-ben'; AutoTokenizer.from_pretrained(n); VitsModel.from_pretrained(n)"; \
    fi

COPY . .

CMD ["python", "bot.py"]
