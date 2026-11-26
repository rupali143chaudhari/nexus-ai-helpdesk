import uvicorn

if __name__ == "__main__":
    print("=" * 64)
    print("  Starting NexusAI Multi-Tenant Helpdesk & RAG Platform")
    print("  Open in browser: http://127.0.0.1:8000")
    print("  API Swagger Docs: http://127.0.0.1:8000/docs")
    print("=" * 64)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
