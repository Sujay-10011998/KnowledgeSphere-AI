"""Connectors: external sources synced into documents. See base.py (provider interface) and sync.py."""
from app.services.connectors.base import ConnectorError, FetchedFile, Provider, RemoteItem
from app.services.connectors.confluence import ConfluenceProvider
from app.services.connectors.google_drive import GoogleDriveProvider
from app.services.connectors.notion import NotionProvider
from app.services.connectors.sharepoint import SharePointProvider
from app.services.connectors.slack import SlackProvider
from app.services.connectors.website import WebsiteProvider

PROVIDERS: dict[str, type[Provider]] = {
    provider.kind: provider
    for provider in (GoogleDriveProvider, SharePointProvider, ConfluenceProvider, NotionProvider, SlackProvider, WebsiteProvider)
}


def provider_class(kind: str) -> type[Provider]:
    try:
        return PROVIDERS[kind]
    except KeyError:
        raise ConnectorError(f"Unknown connector type: {kind}") from None


__all__ = ["PROVIDERS", "ConnectorError", "FetchedFile", "Provider", "RemoteItem", "provider_class"]
