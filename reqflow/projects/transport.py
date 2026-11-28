"""Only progress references cross the existing PeerSession file mailboxes."""
import hashlib
import json

from reqflow.peers import PeerSession


class ProjectPeerTransport:
    def __init__(self, store):
        self.store = store
        self.sessions = {}

    def peer_id(self, project_id):
        identity = str(self.store.path.resolve()).casefold() + ":" + project_id
        return "proj_" + hashlib.sha256(identity.encode()).hexdigest()[:20]

    def sync(self):
        active = set(self.store.peer_project_ids())
        for project_id in set(self.sessions) - active:
            self.sessions.pop(project_id).unpublish()
        for project_id in active:
            if project_id not in self.sessions:
                self.sessions[project_id] = PeerSession(peer_id=self.peer_id(project_id),
                    name="project-" + project_id, cwd=str(self.store.path.parent),
                    session_id="project:" + project_id, user_id=project_id,
                    profile_name="project-progress-only")
            self.sessions[project_id].heartbeat()

    def send(self, delivery):
        target = delivery["target"]
        if target["source_project_id"] not in self.sessions or target["target_project_id"] not in self.sessions:
            raise RuntimeError("Project peer is not available")
        envelope = {"protocol": "reqflow.project-progress.v1", "outbox_id": delivery["outbox_id"],
                    "source_project_id": target["source_project_id"], "attempt": delivery["attempts"]}
        self.sessions[target["source_project_id"]].send(self.peer_id(target["target_project_id"]),
            json.dumps(envelope, separators=(",", ":")), delivery="queue")

    def receive(self):
        accepted = 0
        for project_id, session in self.sessions.items():
            for message in session.drain():
                try:
                    envelope = json.loads(message.text)
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(envelope, dict) or envelope.get("protocol") != "reqflow.project-progress.v1":
                    continue
                source = envelope.get("source_project_id")
                outbox_id = envelope.get("outbox_id")
                if not isinstance(source, str) or not isinstance(outbox_id, str):
                    continue
                accepted += self.store.accept_peer_progress(project_id, outbox_id,
                    message.from_peer_id, self.peer_id(source), source)
        return accepted

    def close(self):
        for session in self.sessions.values():
            session.unpublish()
        self.sessions.clear()
