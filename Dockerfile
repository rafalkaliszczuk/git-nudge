FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY git_nudge/ ./git_nudge/

RUN pip install --no-cache-dir .

CMD ["git-nudge"]
