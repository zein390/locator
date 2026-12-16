FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock && useradd --create-home locator && chown locator:locator /app
RUN python -c "import pyarrow.parquet, pyarrow.compute"
COPY *.py ./
COPY CDLA-Permissive-2.0.txt ./
USER locator
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn main:create_app --factory --host 0.0.0.0 --port \"$PORT\" --workers 1"]
