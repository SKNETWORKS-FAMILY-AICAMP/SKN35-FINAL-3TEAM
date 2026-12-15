"""가상 Drive — 실제 Google 계정 없이 연결과 사용자별 접근 차이를 시험한다.

공유 드라이브 권한 테스트의 폴더 구조를 흉내 낸다. Google 의 실제 권한 동작을 증명하는 것은 아니다.
  E1001: 01_공통, 02_영업, 04_개발 / E1002: 01_공통, 03_인사 / E2001: 01_공통
"""

from __future__ import annotations

from .client import FOLDER, FileNotAvailable, Item

DOC = "application/vnd.google-apps.document"
_FOLDERS = {
    "fold-common": ("01_공통", ("E1001", "E1002", "E2001"), ("doc-common", "공통_안내", "사내 공통 안내입니다.")),
    "fold-sales": ("02_영업", ("E1001",), ("doc-sales", "영업_자료", "영업 목표 가상 자료입니다.")),
    "fold-hr": ("03_인사", ("E1002",), ("doc-hr", "인사_자료", "인사 평가 가상 자료입니다.")),
    "fold-dev": ("04_개발", ("E1001",), ("doc-dev", "개발_자료", "개발 일정 가상 자료입니다.")),
}


class FakeDriveClient:
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    def _visible(self) -> dict[str, tuple[Item, str | None, str]]:
        """id → (항목, 상위 폴더 id, 본문). 이 사용자에게 보이는 것만."""
        found = {}
        for folder_id, (name, users, (doc_id, doc_name, body)) in _FOLDERS.items():
            if self.user_id not in users:
                continue
            found[folder_id] = (Item(folder_id, name, FOLDER), None, "")
            found[doc_id] = (Item(doc_id, doc_name, DOC, "2026-12-02T00:00:00Z"), folder_id, body)
        return found

    def list_children(self, folder_id: str | None, limit: int) -> list[Item]:
        visible = self._visible()
        if folder_id is not None and folder_id not in visible:
            return []
        return [item for item, parent, _ in visible.values() if parent == folder_id][:limit]

    def search(self, query: str, limit: int) -> list[Item]:
        word = query.casefold()
        return [item for item, _, body in self._visible().values()
                if not item.is_folder and (word in item.name.casefold() or word in body.casefold())][:limit]

    def get(self, file_id: str) -> Item:
        if file_id not in self._visible():
            raise FileNotAvailable("파일을 찾을 수 없거나 접근 권한이 없습니다.")
        return self._visible()[file_id][0]

    def read_bytes(self, item: Item) -> bytes:
        self.get(item.id)
        return self._visible()[item.id][2].encode("utf-8")
