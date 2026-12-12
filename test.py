from pathlib import Path
import argparse

# Project folders and files. Existing files are never overwritten.
DIRECTORIES = '''
backend/app/core
backend/app/api/v1/endpoints
backend/app/models
backend/app/schemas
backend/app/repositories
backend/app/services
backend/app/document_processing/ingestion
backend/app/document_processing/extractors
backend/app/document_processing/ocr
backend/app/document_processing/normalization
backend/app/document_processing/chunking
backend/app/document_processing/pipeline
backend/app/ai/embeddings
backend/app/ai/vector_store
backend/app/ai/retrieval
backend/app/ai/rag
backend/app/ai/agents
backend/app/workers/tasks
backend/app/utils
backend/migrations/alembic
backend/tests
frontend/src/app/(auth)/login
frontend/src/app/(auth)/register
frontend/src/app/(dashboard)/dashboard
frontend/src/app/(dashboard)/documents
frontend/src/app/(dashboard)/search
frontend/src/app/(dashboard)/chat
frontend/src/app/(dashboard)/workspaces
frontend/src/app/(dashboard)/settings
frontend/src/components
frontend/src/features/auth
frontend/src/features/documents
frontend/src/features/upload
frontend/src/features/search
frontend/src/features/chat
frontend/src/lib
frontend/src/hooks
frontend/src/stores
frontend/src/types
frontend/src/providers
storage/uploads
storage/extracted
storage/processed
chroma_data
scripts
docs
.github/workflows
'''

FILES = '''
README.md .env .env.example .gitignore docker-compose.yml requirements.txt pyproject.toml
backend/fastapi_server.py backend/requirements.txt backend/Dockerfile
backend/app/__init__.py backend/app/main.py
backend/app/core/config.py backend/app/core/database.py backend/app/core/security.py backend/app/core/jwt.py backend/app/core/logging.py
backend/app/api/v1/router.py
backend/app/api/v1/endpoints/auth.py backend/app/api/v1/endpoints/users.py backend/app/api/v1/endpoints/organizations.py backend/app/api/v1/endpoints/workspaces.py backend/app/api/v1/endpoints/documents.py backend/app/api/v1/endpoints/upload.py backend/app/api/v1/endpoints/search.py backend/app/api/v1/endpoints/chat.py backend/app/api/v1/endpoints/summaries.py backend/app/api/v1/endpoints/comparisons.py backend/app/api/v1/endpoints/admin.py
backend/app/models/user.py backend/app/models/organization.py backend/app/models/workspace.py backend/app/models/document.py backend/app/models/document_version.py backend/app/models/chat.py backend/app/models/refresh_token.py backend/app/models/processing_job.py backend/app/models/audit_log.py
backend/app/schemas/auth.py backend/app/schemas/user.py backend/app/schemas/document.py backend/app/schemas/upload.py backend/app/schemas/search.py backend/app/schemas/chat.py
backend/app/repositories/user_repository.py backend/app/repositories/document_repository.py backend/app/repositories/workspace_repository.py
backend/app/services/auth_service.py backend/app/services/user_service.py backend/app/services/document_service.py backend/app/services/workspace_service.py backend/app/services/audit_service.py
backend/app/document_processing/ingestion/ingestion_service.py backend/app/document_processing/ingestion/file_detector.py backend/app/document_processing/ingestion/file_registry.py backend/app/document_processing/ingestion/file_validator.py
backend/app/document_processing/extractors/base.py backend/app/document_processing/extractors/pdf_extractor.py backend/app/document_processing/extractors/docx_extractor.py backend/app/document_processing/extractors/doc_extractor.py backend/app/document_processing/extractors/txt_extractor.py backend/app/document_processing/extractors/csv_extractor.py backend/app/document_processing/extractors/excel_extractor.py backend/app/document_processing/extractors/image_extractor.py backend/app/document_processing/extractors/powerpoint_extractor.py backend/app/document_processing/extractors/html_extractor.py backend/app/document_processing/extractors/json_extractor.py backend/app/document_processing/extractors/xml_extractor.py backend/app/document_processing/extractors/audio_extractor.py backend/app/document_processing/extractors/video_extractor.py
backend/app/document_processing/ocr/ocr_service.py backend/app/document_processing/ocr/tesseract_ocr.py backend/app/document_processing/ocr/vision_ocr.py
backend/app/document_processing/normalization/text_normalizer.py backend/app/document_processing/normalization/metadata_normalizer.py backend/app/document_processing/normalization/structure_normalizer.py
backend/app/document_processing/chunking/text_chunker.py backend/app/document_processing/chunking/table_chunker.py backend/app/document_processing/chunking/image_chunker.py backend/app/document_processing/chunking/chunking_service.py
backend/app/document_processing/pipeline/processing_pipeline.py backend/app/document_processing/pipeline/indexing_pipeline.py
backend/app/ai/embeddings/embedding_service.py backend/app/ai/embeddings/embedding_provider.py
backend/app/ai/vector_store/chroma_client.py backend/app/ai/vector_store/index_manager.py
backend/app/ai/retrieval/vector_search.py backend/app/ai/retrieval/bm25_search.py backend/app/ai/retrieval/hybrid_search.py backend/app/ai/retrieval/reranker.py
backend/app/ai/rag/rag_service.py backend/app/ai/rag/prompt_templates.py backend/app/ai/rag/citation_service.py
backend/app/ai/agents/graph.py backend/app/ai/agents/coordinator_agent.py backend/app/ai/agents/search_agent.py backend/app/ai/agents/summary_agent.py backend/app/ai/agents/comparison_agent.py
backend/app/workers/worker.py backend/app/workers/tasks/document_tasks.py backend/app/workers/tasks/embedding_tasks.py
backend/app/utils/file_utils.py backend/app/utils/exceptions.py
backend/tests/test_auth.py backend/tests/test_documents.py backend/tests/test_upload.py backend/tests/test_rag.py
frontend/package.json frontend/next.config.ts frontend/tsconfig.json frontend/Dockerfile
frontend/src/app/layout.tsx frontend/src/app/page.tsx
frontend/src/app/(auth)/login/page.tsx frontend/src/app/(auth)/register/page.tsx
frontend/src/app/(dashboard)/dashboard/page.tsx frontend/src/app/(dashboard)/documents/page.tsx frontend/src/app/(dashboard)/search/page.tsx frontend/src/app/(dashboard)/chat/page.tsx frontend/src/app/(dashboard)/workspaces/page.tsx frontend/src/app/(dashboard)/settings/page.tsx
frontend/src/lib/api.ts frontend/src/lib/utils.ts
scripts/init_db.py scripts/create_admin.py
docs/ARCHITECTURE.md docs/API.md docs/FILE_INGESTION.md docs/SETUP.md
.github/workflows/ci.yml
'''

ENV = '''APP_NAME=KnowledgeSphere AI
APP_ENV=development
DEBUG=true
BACKEND_HOST=127.0.0.1
BACKEND_PORT=8002
BACKEND_URL=http://127.0.0.1:8002
FRONTEND_URL=http://localhost:3000
CORS_ORIGINS=http://localhost:3000

DATABASE_URL=sqlite:///./knowledge_sphere.db
NEON_DATABASE_URL=

JWT_SECRET_KEY=CHANGE_ME_USE_A_RANDOM_SECRET
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7

UPLOAD_DIR=storage/uploads
EXTRACTED_DIR=storage/extracted
PROCESSED_DIR=storage/processed
MAX_UPLOAD_SIZE_MB=100

CHROMA_PERSIST_DIRECTORY=chroma_data
CHROMA_COLLECTION_NAME=knowledge_documents

EMBEDDING_PROVIDER=sentence_transformers
EMBEDDING_MODEL=BAAI/bge-large-en-v1.5
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_EMBEDDING_MODEL=nomic-embed-text

LLM_PROVIDER=openai_compatible
OPENAI_BASE_URL=https://api.groq.com/openai/v1
OPENAI_API_KEY=
OPENAI_MODEL=openai/gpt-oss-120b
OLLAMA_LLM_MODEL=llama3.1

CHUNK_SIZE=1000
CHUNK_OVERLAP=200
TOP_K=5
RERANK_TOP_K=3
OCR_PROVIDER=tesseract
TESSERACT_CMD=tesseract
LOG_LEVEL=INFO
'''

GITIGNORE = '''.env
.env.*
!.env.example
__pycache__/
*.py[cod]
.venv/
venv/
storage/
chroma_data/
*.db
node_modules/
.next/
dist/
build/
.pytest_cache/
.coverage
'''

SERVER = '''import os
import uvicorn
from app.main import app

if __name__ == "__main__":
    # Local default: 127.0.0.1:8002; hosted services can set PORT and BACKEND_HOST.
    host = os.getenv("BACKEND_HOST", "127.0.0.1")
    port = int(os.getenv("PORT", os.getenv("BACKEND_PORT", "8002")))
    uvicorn.run(app, host=host, port=port)
'''

MAIN = '''from fastapi import FastAPI

app = FastAPI(
    title="KnowledgeSphere AI",
    description="Enterprise AI Knowledge Management and RAG Platform",
    version="1.0.0",
)

@app.get("/")
def root():
    return {"message": "KnowledgeSphere AI backend is running"}

@app.get("/health")
def health():
    return {"status": "healthy"}
'''

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", nargs="?", help="Destination directory")
    args = parser.parse_args()
    destination = args.directory or input("Enter destination directory path: ").strip().strip('"')
    if not destination:
        print("No path supplied; exiting.")
        return

    root = Path(destination).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    for folder in DIRECTORIES.strip().splitlines():
        (root / folder.strip()).mkdir(parents=True, exist_ok=True)

    special = {
        ".env": ENV,
        ".env.example": ENV.replace("CHANGE_ME_USE_A_RANDOM_SECRET", "replace_with_random_secret"),
        ".gitignore": GITIGNORE,
        "backend/fastapi_server.py": SERVER,
        "backend/app/main.py": MAIN,
        "README.md": "# KnowledgeSphere AI\\n\\nEnterprise AI Knowledge Management and RAG Platform.\\n",
    }

    created = 0
    skipped = 0
    for relative in FILES.split():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            skipped += 1
            continue
        target.write_text(special.get(relative, ""), encoding="utf-8")
        created += 1

    # Add package markers for Python directories.
    for folder in (root / "backend/app").rglob("*"):
        if folder.is_dir():
            marker = folder / "__init__.py"
            if not marker.exists():
                marker.write_text("", encoding="utf-8")
                created += 1

    print(f"Project created at: {root}")
    print(f"Files created: {created}; existing files preserved: {skipped}")
    print("Open this folder in VS Code. Review .env before using API keys.")

if __name__ == "__main__":
    main()
