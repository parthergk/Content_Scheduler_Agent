from fastapi import FastAPI

app = FastAPI(
    title="Content_Scheduler_Agent",
    description="Agent to schedule the content",
    version="0.0.1",
)


@app.get("/")
def root():
    return {"message": "hello"}