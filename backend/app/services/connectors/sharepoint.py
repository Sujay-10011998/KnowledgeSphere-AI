"""SharePoint document libraries and OneDrive, through Microsoft Graph."""
from __future__ import annotations

from typing import Iterator
from urllib.parse import quote

from app.document_processing.ingestion.file_registry import FILE_TYPES
from app.services.connectors.base import FetchedFile, Field, Provider, RemoteItem, parse_time

GRAPH = "https://graph.microsoft.com/v1.0"
MAX_FOLDERS = 200


class SharePointProvider(Provider):
    kind = "sharepoint"
    label = "SharePoint / OneDrive"
    description = "Files in a SharePoint document library or OneDrive folder (Microsoft Graph)."
    help = (
        "Without an app registration, sign in to Microsoft Graph Explorer (developer.microsoft.com/graph/graph-explorer), "
        "consent to Files.Read.All (and Sites.Read.All for SharePoint) under \"Modify permissions\", then copy the token "
        "from the \"Access token\" tab. It is valid for about an hour, so scheduled syncs need a fresh token or a refresh "
        "token with the client ID (and secret, for confidential clients) of an app your tenant already has. "
        "Leave Site ID and Drive ID empty for your own OneDrive. For a SharePoint site run "
        "GET https://graph.microsoft.com/v1.0/sites/<tenant>.sharepoint.com:/sites/<site-name> in Graph Explorer and copy "
        "its \"id\"; a specific library's Drive ID comes from GET /sites/<site-id>/drives."
    )
    config_fields = (
        Field("site_id", "Site ID", placeholder="contoso.sharepoint.com,1234…,5678… (empty = your OneDrive)"),
        Field("drive_id", "Drive ID (optional)", placeholder="b!…", help="A specific document library; default: the site's main library"),
        Field("folder_path", "Folder path", placeholder="Shared Documents/Policies (empty = whole library)"),
        Field("include_subfolders", "Include subfolders", kind="boolean", default=True),
        Field("max_items", "Maximum files per sync", kind="number", default=500),
    )
    credential_fields = (
        Field("access_token", "Access token", kind="password", required=True, placeholder="eyJ0eXAi…"),
        Field("refresh_token", "Refresh token (optional)", kind="password"),
        Field("client_id", "Client ID (for refresh)"),
        Field("client_secret", "Client secret (for refresh, if any)", kind="password"),
        Field("tenant_id", "Tenant ID (for refresh)", placeholder="common"),
    )

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.credentials.get('access_token', '')}"}

    def refresh_token(self) -> bool:
        refresh, client_id = self.credentials.get("refresh_token"), self.credentials.get("client_id")
        if not (refresh and client_id):
            return False
        tenant = self.credentials.get("tenant_id") or "common"
        data = {
            "grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id,
            "scope": "https://graph.microsoft.com/.default offline_access",
        }
        if self.credentials.get("client_secret"):
            data["client_secret"] = self.credentials["client_secret"]
        try:
            response = self.client.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data=data)
        except Exception:
            return False
        if response.status_code >= 400:
            return False
        body = response.json()
        if not body.get("access_token"):
            return False
        self.credentials = {**self.credentials, "access_token": body["access_token"]}
        if body.get("refresh_token"):
            self.credentials["refresh_token"] = body["refresh_token"]
        self.updated_credentials = self.credentials
        return True

    def _drive(self) -> str:
        if self.config.get("drive_id"):
            return f"{GRAPH}/drives/{self.config['drive_id']}"
        if self.config.get("site_id"):
            return f"{GRAPH}/sites/{self.config['site_id']}/drive"
        return f"{GRAPH}/me/drive"

    def _folder_url(self) -> str:
        path = str(self.config.get("folder_path") or "").strip("/")
        if not path:
            return f"{self._drive()}/root"
        return f"{self._drive()}/root:/{quote(path)}:"

    def test(self) -> str:
        drive = self.request("GET", self._drive()).json()
        folder = self.request("GET", self._folder_url()).json()
        owner = (drive.get("owner") or {}).get("user", {}).get("displayName") or (drive.get("owner") or {}).get("group", {}).get("displayName")
        where = f"folder “{folder.get('name')}”" if self.config.get("folder_path") else "the whole library"
        return f"Connected to {drive.get('name') or 'drive'}{f' ({owner})' if owner else ''}; {where}"

    def _children(self, url: str) -> Iterator[dict]:
        next_url: str | None = f"{url}/children?$top=200&$select=id,name,file,folder,lastModifiedDateTime,size,webUrl"
        while next_url:
            body = self.request("GET", next_url).json()
            yield from body.get("value", [])
            next_url = body.get("@odata.nextLink")

    def list_items(self) -> Iterator[RemoteItem]:
        folders = [self._folder_url()]
        visited = 0
        count = 0
        while folders and visited < MAX_FOLDERS:
            url = folders.pop(0)
            visited += 1
            for entry in self._children(url):
                if "folder" in entry:
                    if self.config.get("include_subfolders", True):
                        folders.append(f"{self._drive()}/items/{entry['id']}")
                    continue
                if "file" not in entry:
                    continue
                name = entry.get("name") or entry["id"]
                if "." + name.rsplit(".", 1)[-1].lower() not in FILE_TYPES:
                    continue
                yield RemoteItem(
                    external_id=entry["id"],
                    name=name,
                    modified_at=parse_time(entry.get("lastModifiedDateTime")),
                    url=entry.get("webUrl"),
                    size=entry.get("size"),
                )
                count += 1
                if count >= self.max_items():
                    return

    def fetch(self, item: RemoteItem) -> FetchedFile:
        response = self.request("GET", f"{self._drive()}/items/{item.external_id}/content")
        return FetchedFile(item.name, response.content, response.headers.get("content-type"))
