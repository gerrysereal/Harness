# Build with repository root as context:
# docker build -f apps/qa-runner/Dockerfile -t harness-qa-runner .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /runner
RUN pip install --no-cache-dir 'httpx>=0.28,<1' 'pydantic>=2,<3' \
    && adduser --disabled-password --gecos "" runner
COPY apps/api/app/evals/qa_runner.py ./app/evals/qa_runner.py
COPY apps/api/app/schemas/qa_runner.py ./app/schemas/qa_runner.py
COPY apps/api/app/security/public_http.py ./app/security/public_http.py
USER runner
# Background worker; no inbound port or shell execution API.
CMD ["python", "-m", "app.evals.qa_runner", "--loop"]
