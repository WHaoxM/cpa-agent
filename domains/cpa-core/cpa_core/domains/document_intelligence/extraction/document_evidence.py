"""Project source blocks and page coverage without scoring or persistence."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DocumentArtifact:
    text: str
    blocks: list
    metadata: dict
    engine: str


def assemble_document_evidence(document: DocumentArtifact, profile: dict) -> dict:
    blocks = [{"block_id": block.block_id, "text": block.text,
               "page": block.page + 1 if block.page is not None else None,
               "block_type": block.block_type}
              for block in document.blocks]
    page_count = document.metadata.get("pages") or document.metadata.get("page_count")
    observed = sorted({block["page"] for block in blocks
                       if block["text"].strip() and block["page"] is not None})
    missing = [page for page in range(1, int(page_count) + 1) if page not in observed] if page_count else []
    return {"blocks": blocks, "page_count": page_count, "observed_pages": observed,
            "missing_pages": missing, "engine": document.engine,
            "coverage": "partial" if missing else "unverified", "accuracy_verified": False,
            "profile_field_count": len(profile)}
