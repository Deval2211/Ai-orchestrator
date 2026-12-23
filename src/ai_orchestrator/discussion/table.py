"""Discussion table: heterogeneous seats deliberate in parallel, a chair synthesizes.

One parallel round (v2 §4): every seat answers independently from its own
registry resource, then a chair turns the preserved responses into one
structured proposal. Seats are read-only and prompts/responses are redacted
and bounded before they are persisted.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from ..adapters import AdapterFactory, build_adapter
from ..adapters.base import AdapterRequest
from ..config import OrchestratorConfig
from ..store.db import Database
from ..errors import NotFoundError, OrchestratorError
from ..privacy.redact import bound_text, redact
from ..registry.accounts import Registry
from ..util import dumps, loads, new_id, utc_now

#: Persistence caps: prompts and responses are bounded before they are stored.
MAX_PROMPT_BYTES = 8_000
MAX_RESPONSE_BYTES = 16_000
MAX_SEAT_EXCERPT_BYTES = 2_000


class DiscussionError(OrchestratorError):
    """The table could not produce a proposal."""

    error_class = "discussion_failed"


class DiscussionTable:
    """Create, run and read durable discussion records."""

    def __init__(
        self,
        db: Database,
        config: OrchestratorConfig,
        registry: Registry,
        adapter_factory: AdapterFactory | None = None,
    ) -> None:
        self.db = db
        self.config = config
        self.registry = registry
        self.adapter_factory = adapter_factory

    # -- creation and reads ----------------------------------------------------

    def create(
        self,
        topic: str,
        seats: list[dict[str, Any]],
        phase: str | None = None,
        chair_agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist a pending discussion and its seats; return the full record."""
        if not topic or not topic.strip():
            raise ValueError("topic must be a non-empty string")
        if not seats:
            raise ValueError("a discussion needs at least one seat")
        normalized = [self._normalize_seat(seat) for seat in seats]

        discussion_id = new_id("disc")
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO discussions (
                    id, topic, phase, status, chair_agent_spec_id, created_at, updated_at
                ) VALUES (?, ?, ?, 'pending', ?, ?, ?)
                """,
                (discussion_id, topic, phase, chair_agent_spec_id, now, now),
            )
            for seat in normalized:
                conn.execute(
                    """
                    INSERT INTO discussion_seats (
                        id, discussion_id, role, agent_spec_id, provider_instance_id,
                        required, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        new_id("seat"),
                        discussion_id,
                        seat["role"],
                        seat["agent_spec_id"],
                        seat["provider_instance_id"],
                        int(seat["required"]),
                        now,
                    ),
                )
        return self.get(discussion_id)

    def get(self, discussion_id: str) -> dict[str, Any]:
        """Return one discussion with seats and messages; raise if missing."""
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT * FROM discussions WHERE id = ?", (discussion_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"discussion {discussion_id!r} not found")
            seat_rows = conn.execute(
                "SELECT * FROM discussion_seats WHERE discussion_id = ? ORDER BY rowid",
                (discussion_id,),
            ).fetchall()
            message_rows = conn.execute(
                "SELECT * FROM discussion_messages WHERE discussion_id = ? ORDER BY id",
                (discussion_id,),
            ).fetchall()

        return {
            "id": row["id"],
            "topic": row["topic"],
            "phase": row["phase"],
            "status": row["status"],
            "chair_agent_spec_id": row["chair_agent_spec_id"],
            "proposal": loads(row["proposal_json"], None),
            "error": loads(row["error_json"], None),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "seats": [
                {
                    "id": seat["id"],
                    "role": seat["role"],
                    "provider_instance_id": seat["provider_instance_id"],
                    "required": bool(seat["required"]),
                    "status": seat["status"],
                    "response": loads(seat["response_json"], None),
                    "error": loads(seat["error_json"], None),
                }
                for seat in seat_rows
            ],
            "messages": [
                {
                    "id": message["id"],
                    "seat_id": message["seat_id"],
                    "role": message["role"],
                    "content": message["content"],
                    "evidence": loads(message["evidence_json"], {}),
                    "created_at": message["created_at"],
                }
                for message in message_rows
            ],
        }

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        """List recent discussions, newest first."""
        with self.db.reader() as conn:
            rows = conn.execute(
                "SELECT id, topic, phase, status, chair_agent_spec_id, created_at, updated_at "
                "FROM discussions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- run -------------------------------------------------------------------

    def run(self, discussion_id: str) -> dict[str, Any]:
        """Run one parallel seat round plus chair synthesis; return the record."""
        discussion = self.get(discussion_id)
        seats = discussion["seats"]

        # Candidates are read before any thread starts; connections never cross threads.
        candidates = {item["instance"]["id"]: item for item in self.registry.candidates()}
        self._mark_running(discussion_id)

        timeout = float(self.config.adapter_timeout_seconds) + 5.0
        results: list[dict[str, Any]] = []
        pool = ThreadPoolExecutor(max_workers=max(1, len(seats)))
        try:
            futures = [
                pool.submit(
                    self._run_seat,
                    seat,
                    candidates.get(seat["provider_instance_id"]),
                    discussion["topic"],
                    discussion["phase"],
                )
                for seat in seats
            ]
            for seat, future in zip(seats, futures):
                try:
                    results.append(future.result(timeout=timeout))
                except FutureTimeoutError:
                    results.append(
                        self._failed_result(
                            seat, "timeout", f"seat did not answer within {timeout:.0f}s"
                        )
                    )
                except Exception as exc:  # defensive: _run_seat catches its own errors
                    results.append(self._failed_result(seat, "internal", str(exc)))
        finally:
            # A timed-out seat cannot block quorum or the caller.
            pool.shutdown(wait=False, cancel_futures=True)

        for result in results:
            self._record_seat(discussion_id, result)

        failed_required = [item for item in results if not item["ok"] and item["seat"]["required"]]
        if failed_required:
            return self._finish_failed(
                discussion_id,
                {
                    "error_class": "discussion_failed",
                    "message": "required seat(s) failed: "
                    + ", ".join(item["seat"]["role"] for item in failed_required),
                    "detail": {"failed_seats": [item["seat"]["id"] for item in failed_required]},
                },
            )

        try:
            synthesis = self._synthesize(discussion, results, candidates)
        except OrchestratorError as exc:
            return self._finish_failed(discussion_id, exc.to_dict())
        except Exception as exc:  # defensive: never leave the record running
            return self._finish_failed(
                discussion_id, {"error_class": "internal", "message": str(exc), "detail": {}}
            )

        self._record_chair(discussion_id, synthesis)
        return self.get(discussion_id)

    # -- seat execution (worker threads; no database access) -------------------

    def _run_seat(
        self,
        seat: dict[str, Any],
        candidate: dict[str, Any] | None,
        topic: str,
        phase: str | None,
    ) -> dict[str, Any]:
        """One seat call; never raises so the chair can still run."""
        try:
            if candidate is None:
                raise DiscussionError(
                    f"provider instance {seat['provider_instance_id']!r} is not registered"
                )
            prompt, _ = self._bounded(self._seat_prompt(seat, topic, phase), MAX_PROMPT_BYTES)
            call = self._call(candidate, prompt)
            text, truncated = self._bounded(call["output"], MAX_RESPONSE_BYTES)
            return {
                "seat": seat,
                "ok": True,
                "text": text,
                "truncated": truncated,
                "response": {
                    "output": text,
                    "truncated": truncated,
                    "provider_instance_id": candidate["instance"]["id"],
                    "native_request_id": call["native_request_id"],
                    "finish_reason": call["finish_reason"],
                    "usage": call["usage"],
                },
                "error": None,
                "events": call["events"],
            }
        except OrchestratorError as exc:
            return self._failed_result(seat, exc.error_class, str(exc), detail=exc.detail)
        except Exception as exc:
            return self._failed_result(seat, "internal", str(exc))

    def _call(self, candidate: dict[str, Any], prompt: str) -> dict[str, Any]:
        """Invoke one adapter for one bounded request."""
        events: list[str] = []

        def emit(event_type: str, payload: dict[str, Any]) -> None:
            events.append(event_type)

        adapter = build_adapter(
            candidate["resource"], candidate["instance"], self.adapter_factory
        )
        result = adapter.execute(
            AdapterRequest(
                prompt=prompt,
                workspace=None,
                timeout_seconds=self.config.adapter_timeout_seconds,
            ),
            emit,
        )
        return {
            "output": result.output or "",
            "usage": dict(result.usage or {}),
            "native_request_id": result.native_request_id,
            "finish_reason": result.finish_reason,
            "events": events,
        }

    @staticmethod
    def _failed_result(
        seat: dict[str, Any],
        error_class: str,
        message: str,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        message = str(redact(message))
        return {
            "seat": seat,
            "ok": False,
            "text": f"[seat failed] {message}",
            "truncated": False,
            "response": None,
            "error": {"error_class": error_class, "message": message, "detail": detail or {}},
            "events": [],
        }

    # -- chair synthesis -------------------------------------------------------

    def _synthesize(
        self,
        discussion: dict[str, Any],
        results: list[dict[str, Any]],
        candidates: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Call the chair over the preserved responses and parse its proposal."""
        successful = [item for item in results if item["ok"]]
        if not successful:
            raise DiscussionError("no seat produced a response; nothing to synthesize")

        chair = next(
            (item for item in successful if "chair" in item["seat"]["role"].lower()),
            successful[-1],
        )
        candidate = candidates.get(chair["seat"]["provider_instance_id"])
        if candidate is None:
            raise DiscussionError(
                f"chair provider instance {chair['seat']['provider_instance_id']!r} "
                "is not registered"
            )

        prompt, _ = self._bounded(self._chair_prompt(discussion, results), MAX_PROMPT_BYTES)
        call = self._call(candidate, prompt)
        raw, truncated = self._bounded(call["output"], MAX_RESPONSE_BYTES)

        seat_responses = [
            {
                "seat_id": item["seat"]["id"],
                "role": item["seat"]["role"],
                "provider_instance_id": item["seat"]["provider_instance_id"],
                "response": (
                    self._bounded(item["text"], MAX_SEAT_EXCERPT_BYTES)[0] if item["ok"] else None
                ),
                "error": None if item["ok"] else item["error"]["message"],
            }
            for item in results
        ]

        parsed = loads(raw, None)
        if isinstance(parsed, dict):
            proposal = parsed
        else:
            proposal = {
                "summary": raw,
                "claims": [],
                "dissent": [],
                "evidence": [],
                "seat_responses": seat_responses,
            }
        return {
            "proposal": proposal,
            "parsed": isinstance(parsed, dict),
            "raw": raw,
            "truncated": truncated,
            "seat_id": chair["seat"]["id"],
            "provider_instance_id": candidate["instance"]["id"],
            "usage": call["usage"],
            "native_request_id": call["native_request_id"],
            "seat_responses": seat_responses,
        }

    # -- persistence -----------------------------------------------------------

    def _mark_running(self, discussion_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE discussions
                SET status = 'running', proposal_json = NULL, error_json = NULL, updated_at = ?
                WHERE id = ?
                """,
                (utc_now(), discussion_id),
            )

    def _record_seat(self, discussion_id: str, result: dict[str, Any]) -> None:
        seat = result["seat"]
        response = result["response"] or {}
        evidence = redact(
            {
                "provider_instance_id": seat["provider_instance_id"],
                "usage": response.get("usage") or {},
                "native_request_id": response.get("native_request_id"),
                "event_count": len(result["events"]),
                "truncated": result["truncated"],
                "error_class": None if result["ok"] else result["error"]["error_class"],
            }
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE discussion_seats
                SET status = ?, response_json = ?, error_json = ?
                WHERE id = ?
                """,
                (
                    "completed" if result["ok"] else "failed",
                    dumps(redact(response)) if result["ok"] else None,
                    None if result["ok"] else dumps(redact(result["error"])),
                    seat["id"],
                ),
            )
            conn.execute(
                """
                INSERT INTO discussion_messages (
                    discussion_id, seat_id, role, content, evidence_json, created_at
                ) VALUES (?, ?, 'seat', ?, ?, ?)
                """,
                (discussion_id, seat["id"], result["text"], dumps(evidence), utc_now()),
            )

    def _record_chair(self, discussion_id: str, synthesis: dict[str, Any]) -> None:
        now = utc_now()
        evidence = redact(
            {
                "provider_instance_id": synthesis["provider_instance_id"],
                "usage": synthesis["usage"],
                "native_request_id": synthesis["native_request_id"],
                "parsed": synthesis["parsed"],
                "truncated": synthesis["truncated"],
                "seat_responses": synthesis["seat_responses"],
            }
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO discussion_messages (
                    discussion_id, seat_id, role, content, evidence_json, created_at
                ) VALUES (?, ?, 'chair', ?, ?, ?)
                """,
                (discussion_id, synthesis["seat_id"], synthesis["raw"], dumps(evidence), now),
            )
            conn.execute(
                """
                UPDATE discussions
                SET status = 'completed', proposal_json = ?, error_json = NULL, updated_at = ?
                WHERE id = ?
                """,
                (dumps(redact(synthesis["proposal"])), now, discussion_id),
            )

    def _finish_failed(self, discussion_id: str, error: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE discussions SET status = 'failed', error_json = ?, updated_at = ? "
                "WHERE id = ?",
                (dumps(redact(error)), utc_now(), discussion_id),
            )
        return self.get(discussion_id)

    # -- prompts and helpers ---------------------------------------------------

    @staticmethod
    def _seat_prompt(seat: dict[str, Any], topic: str, phase: str | None) -> str:
        lines = [
            f"You are the {seat['role']} seat at a discussion table.",
            f"Topic: {topic}",
        ]
        if phase:
            lines.append(f"Phase/part under discussion: {phase}")
        lines.extend(
            [
                "Give a concise position (about 150 words) with explicit claims and any dissent.",
                "Do not invent evidence: cite only what this prompt contains and mark "
                "assumptions as unverified.",
                "Seats are read-only; do not propose or perform workspace writes.",
            ]
        )
        return "\n".join(lines)

    def _chair_prompt(self, discussion: dict[str, Any], results: list[dict[str, Any]]) -> str:
        lines = [
            "You are the Chair/Synthesizer of a discussion table.",
            f"Topic: {discussion['topic']}",
        ]
        if discussion.get("phase"):
            lines.append(f"Phase/part under discussion: {discussion['phase']}")
        lines.append("Seat responses (preserved verbatim):")
        for item in results:
            seat = item["seat"]
            if item["ok"]:
                excerpt = self._bounded(item["text"], MAX_SEAT_EXCERPT_BYTES)[0]
                lines.append(f"- {seat['role']} [{seat['provider_instance_id']}]: {excerpt}")
            else:
                lines.append(
                    f"- {seat['role']} [{seat['provider_instance_id']}]: "
                    f"MISSING ({item['error']['error_class']})"
                )
        lines.extend(
            [
                "Write one structured proposal from these responses only.",
                "Do not introduce new claims: every claim must name the seat it came from.",
                "Preserve dissent and note missing seats when they affect quorum.",
                'Return JSON only with keys: "summary" (string), "claims" '
                '(list of {"claim", "seat"}), "dissent" (list), "evidence" (list).',
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def _bounded(value: str, max_bytes: int) -> tuple[str, bool]:
        return bound_text(redact(str(value)), max_bytes)

    @staticmethod
    def _normalize_seat(seat: dict[str, Any]) -> dict[str, Any]:
        role = str(seat.get("role") or "").strip()
        instance_id = str(seat.get("provider_instance_id") or "").strip()
        if not role:
            raise ValueError("every seat needs a role")
        if not instance_id:
            raise ValueError(f"seat {role!r} needs a provider_instance_id")
        return {
            "role": role,
            "provider_instance_id": instance_id,
            "required": bool(seat.get("required", True)),
            "agent_spec_id": seat.get("agent_spec_id") or None,
        }
