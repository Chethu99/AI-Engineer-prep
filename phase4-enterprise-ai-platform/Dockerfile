FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install runtime dependencies
RUN pip install --no-cache-dir fastapi uvicorn httpx python-dotenv pydantic

# Copy only the production gateway files
COPY governance.py enterprise_gateway.py platform_sdk.py ./

# Security best practice: run as a non-root user
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["uvicorn", "enterprise_gateway:app", "--host", "0.0.0.0", "--port", "8080"]
