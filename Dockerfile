FROM python:3.11-slim
WORKDIR /app

# Optional: bake the claude CLI into the image (needed only for the LLM explanation).
#   docker build --build-arg WITH_CLAUDE=1 -t burn-monitor .
ARG WITH_CLAUDE=0
RUN if [ "$WITH_CLAUDE" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends nodejs npm && \
      npm install -g @anthropic-ai/claude-code && rm -rf /var/lib/apt/lists/*; \
    fi

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Run as a non-root user; the app only needs to write to state/
RUN useradd -m monitor && mkdir -p state && chown -R monitor /app
USER monitor

# Secrets come from the environment at run time, never from the image:
#   docker run --rm -e CLAUDE_KEY -e SLACK_WEBHOOK_URL -v $(pwd)/data:/app/data:ro -v monitor-state:/app/state burn-monitor
ENTRYPOINT ["python", "src/main.py"]
CMD ["run"]
