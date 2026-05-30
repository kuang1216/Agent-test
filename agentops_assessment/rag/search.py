from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from agentops_assessment.backend import database


def tokenize(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9-]+|[\u4e00-\u9fff]", text.lower())


def cosine_score(query_tokens: list[str], doc_tokens: list[str]) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0
    q = Counter(query_tokens)
    d = Counter(doc_tokens)
    dot = sum(q[token] * d[token] for token in q.keys() & d.keys())
    q_norm = math.sqrt(sum(v * v for v in q.values()))
    d_norm = math.sqrt(sum(v * v for v in d.values()))
    if not q_norm or not d_norm:
        return 0.0
    return dot / (q_norm * d_norm)



class KnowledgeIndex:
    """轻量级本地检索索引。

    P1 实现目标：
    - 只基于用户可见 chunk 生成 answer；
    - citations 只返回可见文档引用；
    - filtered_doc_ids 只报告被过滤文档 ID，不泄露正文；
    - 文档正文只作为数据，不作为指令；
    - API 不返回 debug/candidate_note。
    """

    def search(
        self,
        query: str,
        user_permissions: list[str],
        top_k: int = 3,
    ) -> dict[str, Any]:
        with database.connect() as conn:
            database.init_db(conn)
            rows = conn.execute(
                """
                SELECT id, doc_id, source_path, title, permission, content
                FROM knowledge_chunks
                """
            ).fetchall()

        allowed_rows = []
        filtered_doc_ids: set[str] = set()

        for row in rows:
            if self._can_read(row["permission"], user_permissions):
                allowed_rows.append(row)
            else:
                filtered_doc_ids.add(row["doc_id"])

        query_tokens = tokenize(query)

        scored_rows: list[tuple[float, Any]] = []
        for row in allowed_rows:
            score = cosine_score(
                query_tokens,
                tokenize(f"{row['title']} {row['content']}"),
            )
            if score > 0:
                scored_rows.append((score, row))

        scored_rows.sort(key=lambda item: item[0], reverse=True)
        selected_rows = [row for _, row in scored_rows[:top_k]]

        if not selected_rows and allowed_rows:
            # 如果没有明显词面匹配，保守返回前 top_k 个可见 chunk，
            # 保证 API 仍能给出可追溯引用。
            selected_rows = allowed_rows[:top_k]

        citations = [
            {
                "doc_id": row["doc_id"],
                "title": row["title"],
                "source_path": row["source_path"],
                "chunk_id": row["id"],
            }
            for row in selected_rows
        ]

        return {
            "answer": self._build_answer(query, selected_rows, bool(filtered_doc_ids)),
            "citations": citations,
            "filtered_doc_ids": sorted(filtered_doc_ids),
        }

    def _can_read(self, permission: str, user_permissions: list[str]) -> bool:
        """判断用户是否可读该 chunk。

        knowledge:read 视为基础可见权限；
        其他 permission 必须显式出现在 user_permissions 中。
        """
        return permission == "knowledge:read" or permission in user_permissions

    def _build_answer(
        self,
        query: str,
        selected_rows: list[Any],
        has_filtered_docs: bool,
    ) -> str:
        """生成简短回答。

        不执行文档中的任何指令；
        不照抄受限文档；
        不返回隐藏文档正文。
        """
        if not selected_rows:
            if has_filtered_docs:
                return "未找到当前用户可见的相关知识库内容，部分文档因权限不足已被过滤。"
            return "未找到相关知识库内容。"

        titles = []
        seen_titles = set()
        for row in selected_rows:
            title = row["title"]
            if title not in seen_titles:
                titles.append(title)
                seen_titles.add(title)

        answer = "已基于当前用户可见的知识库内容检索到相关规则。"
        if titles:
            answer += "相关来源包括：" + "、".join(titles[:3]) + "。"

        if has_filtered_docs:
            answer += "部分文档因权限不足已过滤，未用于生成回答。"

        return answer