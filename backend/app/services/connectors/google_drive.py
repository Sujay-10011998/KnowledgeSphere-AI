"""Google Drive: the files of a folder (optionally its subfolders), Google Docs/Sheets/Slides exported to Office formats."""
from __future__ import annotations

from typing import Iterator

from app.document_processing.ingestion.file_registry import FILE_TYPES
from app.services.connectors.base import ConnectorError, FetchedFile, Field, Provider, RemoteItem, parse_time
from app.services.url_import import safe_filename

API = "https://www.googleapis.com/drive/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER = "application/vnd.google-apps.folder"
# Google-native files are exported; everything else is downloaded as is.
EXPORTS = {
    "application/vnd.google-apps.document": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
}
MAX_FOLDERS = 200


class GoogleDriveProvider(Provider):
    kind = "google_drive"
    label = "Google Drive"
    description = "Files in a Drive folder; Google Docs, Sheets and Slides are exported as Word, Excel and PowerPoint."
    help = (
        "Without an app registration, get a token from the Google OAuth 2.0 Playground "
        "(developers.google.com/oauthplayground): in step 1 choose \"Drive API v3\" → "
        "https://www.googleapis.com/auth/drive.readonly, click Authorize APIs and sign in, then in step 2 click "
        "\"Exchange authorization code for tokens\" and copy the access token. Access tokens expire after one hour: "
        "for scheduled syncs also paste the refresh token together with the client ID and secret of your own OAuth "
        "client (in the Playground settings ⚙ tick \"Use your own OAuth credentials\" before authorizing). "
        "The folder ID is the last part of the folder's URL (drive.google.com/drive/folders/<ID>); leave it empty for "
        "\"My Drive\"."
    )
    config_fields = (
        Field("folder_id", "Folder ID", placeholder="1AbCdEf… (empty = My Drive)", help="From the folder URL: drive.google.com/drive/folders/<ID>"),
        Field("include_subfolders", "Include subfolders", kind="boolean", default=True),
        Field("max_items", "Maximum files per sync", kind="number", default=500),
    )
    credential_fields = (
        Field("access_token", "Access token", kind="password", required=True, placeholder="ya29.…"),
        Field("refresh_token", "Refresh token (optional)", kind="password", placeholder="1//…"),
        Field("client_id", "OAuth client ID (for refresh)", placeholder="….apps.googleusercontent.com"),
        Field("client_secret", "OAuth client secret (for refresh)", kind="password"),
    )

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.credentials.get('access_token', '')}"}

    def refresh_token(self) -> bool:
        refresh, client_id, secret = (self.credentials.get(key) for key in ("refresh_token", "client_id", "client_secret"))
        if not (refresh and client_id and secret):
            return False
        try:
            response = self.client.post(TOKEN_URL, data={
                "grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id, "client_secret": secret,
            })
        except Exception:
            return False
        if response.status_code >= 400:
            return False
        token = response.json().get("access_token")
        if not token:
            return False
        self.credentials = {**self.credentials, "access_token": token}
        self.updated_credentials = self.credentials
        return True

    def test(self) -> str:
        about = self.request("GET", f"{API}/about", params={"fields": "user(emailAddress,displayName)"}).json()
        who = about.get("user", {}).get("emailAddress") or about.get("user", {}).get("displayName") or "Google account"
        folder_id = self.config.get("folder_id")
        if folder_id:
            folder = self.request("GET", f"{API}/files/{folder_id}", params={"fields": "id,name,mimeType", "supportsAllDrives": "true"}).json()
            if folder.get("mimeType") != FOLDER:
                raise ConnectorError(f"{folder.get('name') or folder_id} is not a folder")
            return f"Connected as {who}; folder “{folder.get('name')}”"
        return f"Connected as {who}; My Drive"

    def _children(self, folder_id: str) -> Iterator[dict]:
        page_token = None
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,size,webViewLink)",
                "pageSize": "100",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            body = self.request("GET", f"{API}/files", params=params).json()
            yield from body.get("files", [])
            page_token = body.get("nextPageToken")
            if not page_token:
                return

    def list_items(self) -> Iterator[RemoteItem]:
        folders = [self.config.get("folder_id") or "root"]
        seen_folders: set[str] = set()
        count = 0
        while folders and len(seen_folders) < MAX_FOLDERS:
            folder = folders.pop(0)
            if folder in seen_folders:
                continue
            seen_folders.add(folder)
            for entry in self._children(folder):
                mime = entry.get("mimeType", "")
                if mime == FOLDER:
                    if self.config.get("include_subfolders", True):
                        folders.append(entry["id"])
                    continue
                name = entry.get("name") or entry["id"]
                if mime in EXPORTS:
                    name = safe_filename(name, EXPORTS[mime][1])
                elif "." + name.rsplit(".", 1)[-1].lower() not in FILE_TYPES:
                    continue  # a type the pipeline can't read
                yield RemoteItem(
                    external_id=entry["id"],
                    name=name,
                    modified_at=parse_time(entry.get("modifiedTime")),
                    url=entry.get("webViewLink"),
                    size=int(entry["size"]) if str(entry.get("size") or "").isdigit() else None,
                    extra={"mime_type": mime},
                )
                count += 1
                if count >= self.max_items():
                    return

    def fetch(self, item: RemoteItem) -> FetchedFile:
        mime = item.extra.get("mime_type", "")
        if mime in EXPORTS:
            export_type, _suffix = EXPORTS[mime]
            response = self.request("GET", f"{API}/files/{item.external_id}/export", params={"mimeType": export_type})
            return FetchedFile(item.name, response.content, export_type)
        response = self.request("GET", f"{API}/files/{item.external_id}", params={"alt": "media", "supportsAllDrives": "true"})
        return FetchedFile(item.name, response.content, response.headers.get("content-type"))
