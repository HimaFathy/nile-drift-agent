# One command to see the whole thing work:
#   docker build -t nile-drift-agent . && docker run --rm nile-drift-agent
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts
COPY tests ./tests
COPY Makefile ./

RUN pip install --no-cache-dir -e ".[dev]"

# The harness is the point of the project, so the default command runs it and
# fails the container if the agent ever reports success on a wrong table.
CMD ["make", "verify"]
