from app.worker.celery_app import celery_app

@celery_app.task
def analyze_image(image_id: str):
    print(f"Analyzing image: {image_id}")