FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd --gid 10001 portal && useradd --uid 10001 --gid portal --create-home portal && mkdir /state && chown portal /state
COPY app.py .
COPY templates/ templates/
COPY static/ static/
USER portal
CMD ["waitress-serve", "--listen=0.0.0.0:8080", "--call", "app:create_app"]
