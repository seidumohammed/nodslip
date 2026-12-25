FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./
# These values are used only while building. The real ones come from the host.
RUN SECRET_KEY=build DATABASE_URL=postgres://build python manage.py collectstatic --noinput
RUN useradd --system --no-create-home app
USER app
EXPOSE 10000
CMD ["python", "scripts/start.py"]
