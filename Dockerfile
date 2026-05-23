FROM cadquery/cadquery:latest

WORKDIR /app

COPY . .

RUN pip install --no-cache-dir -r requirements.txt

CMD ["python", "-m", "gunicorn", "app:app", "--bind", "0.0.0.0:8000"]