"""A renewable storage lease shared by connector instances for one Atlas project."""

import hashlib
import threading

from azure.core.exceptions import ResourceExistsError
from azure.storage.blob import BlobServiceClient


class ExecutionLock:
    def __init__(self, connection_string, project_id):
        service = BlobServiceClient.from_connection_string(connection_string)
        self.container = service.get_container_client("mongodb-atlas-locks")
        name = hashlib.sha256(project_id.encode("utf-8")).hexdigest()
        self.blob = self.container.get_blob_client(name)
        self.lease = None
        self.stop = threading.Event()
        self.renewal_error = None
        self.thread = None

    def __enter__(self):
        try:
            self.container.create_container()
        except ResourceExistsError:
            pass
        try:
            self.blob.upload_blob(b"", overwrite=False)
        except ResourceExistsError:
            pass
        self.lease = self.blob.acquire_lease(lease_duration=60)
        self.thread = threading.Thread(target=self._renew, daemon=True)
        self.thread.start()
        return self

    def _renew(self):
        while not self.stop.wait(15):
            try:
                self.lease.renew()
            except Exception as exc:
                self.renewal_error = exc
                self.stop.set()

    def ensure_owned(self):
        if self.renewal_error is not None:
            raise RuntimeError("MongoDB Atlas execution lease was lost") from self.renewal_error
        self.lease.renew()

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        self.thread.join()
        self.lease.release()
