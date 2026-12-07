"""Google Drive v3 읽기 전용 클라이언트. 쓰기·삭제·공유 변경 호출은 두지 않는다.

모든 호출은 직원 본인의 토큰으로 나가므로, 어떤 파일이 보이는지는 Google 의 공유 권한이 정한다.
"""

from __future__ import annotations

from dataclasses import dataclass

FOLDER = "application/vnd.google-apps.folder"
# Google 문서 형식은 내려받기 대신 텍스트로 내보낸다. 스프레드시트의 csv 는 첫 번째 시트만 나온다.
EXPORTS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}
FIELDS = "id,name,mimeType,modifiedTime,size,webViewLink"  # webViewLink: 브라우저에서 여는 주소


class FileNotAvailable(RuntimeError):
    """없는 파일과 권한 없는 파일을 구분하지 않는다 (존재 여부를 알려주지 않기 위해)."""


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    mime_type: str
    modified: str = ""
    size: int = 0
    link: str = ""  # Google Drive 에서 여는 주소 (권한은 Google 이 다시 확인)

    @property
    def is_folder(self) -> bool:
        return self.mime_type == FOLDER


def _item(raw: dict) -> Item:
    return Item(raw["id"], raw.get("name", ""), raw.get("mimeType", ""), raw.get("modifiedTime", ""),
                int(raw.get("size", 0) or 0), raw.get("webViewLink", ""))


def quote(text: str) -> str:
    """Drive 검색식 문자열 안에 넣을 값 (역슬래시와 작은따옴표를 막는다)."""
    return text.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveClient:
    def __init__(self, credentials_loader) -> None:
        self._load = credentials_loader

    def _files(self):
        from googleapiclient.discovery import build

        # httplib2 는 스레드에 안전하지 않아 호출마다 만든다.
        return build("drive", "v3", credentials=self._load(), cache_discovery=False).files()

    def _list(self, q: str, limit: int, **extra) -> list[Item]:
        response = self._call(lambda: self._files().list(
            q=q, pageSize=limit, fields=f"files({FIELDS})",
            supportsAllDrives=True, includeItemsFromAllDrives=True, **extra,
        ).execute())
        return [_item(raw) for raw in response.get("files", [])]

    def list_children(self, folder_id: str | None, limit: int) -> list[Item]:
        if folder_id is None:  # 시작 위치: 나에게 공유된 항목
            return self._list("sharedWithMe and trashed = false", limit)
        return self._list(f"'{quote(folder_id)}' in parents and trashed = false", limit, corpora="allDrives")

    def search(self, query: str, limit: int) -> list[Item]:
        if not query:
            return self._list(f"trashed = false and mimeType != '{FOLDER}'", limit,
                              corpora="allDrives", orderBy="modifiedTime desc")
        word = quote(query)
        # 이름이 맞는 파일을 앞에 둔다. 본문 검색 결과에 밀리면 모델이 엉뚱한 파일을 고른다.
        named = self._list(f"name contains '{word}' and trashed = false", limit, corpora="allDrives")
        others = self._list(f"(name contains '{word}' or fullText contains '{word}') and trashed = false",
                            limit, corpora="allDrives")
        return list({item.id: item for item in [*named, *others]}.values())[:limit]

    def get(self, file_id: str) -> Item:
        return _item(self._call(lambda: self._files().get(
            fileId=file_id, fields=FIELDS, supportsAllDrives=True).execute()))

    def read_bytes(self, item: Item) -> bytes:
        if item.mime_type in EXPORTS:
            return self._call(lambda: self._files().export(
                fileId=item.id, mimeType=EXPORTS[item.mime_type]).execute())
        return self._call(lambda: self._files().get_media(fileId=item.id, supportsAllDrives=True).execute())

    @staticmethod
    def _call(run):
        from googleapiclient.errors import HttpError

        try:
            return run()
        except HttpError as exc:
            if b"accessNotConfigured" in (exc.content or b""):  # 설정 문제는 권한 거부와 구분해 알린다
                raise FileNotAvailable("Google Cloud 프로젝트에서 Drive API 를 사용 설정해야 합니다.") from exc
            if exc.resp.status in (403, 404):
                raise FileNotAvailable("파일을 찾을 수 없거나 접근 권한이 없습니다.") from exc
            raise
