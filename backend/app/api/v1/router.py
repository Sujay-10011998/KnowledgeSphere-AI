from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    api_keys,
    comments,
    connectors,
    drafts,
    extractions,
    faq,
    jobs,
    quality,
    reviews,
    saved_searches,
    shares,
    tabular,
    webhooks,
    auth,
    chat,
    comparisons,
    convert,
    documents,
    knowledge_bases,
    notifications,
    organizations,
    search,
    summaries,
    upload,
    users,
    workspaces,
)

api_router = APIRouter()
for endpoint in (
    auth, users, upload, documents, search, chat, organizations, workspaces,
    summaries, comparisons, admin, knowledge_bases, notifications, convert,
    connectors, api_keys, webhooks, jobs, quality, tabular, extractions, drafts,
    comments, reviews, faq, saved_searches, shares,
):
    api_router.include_router(endpoint.router)
