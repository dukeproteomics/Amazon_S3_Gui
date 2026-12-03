"""
S3 Manager - Handles all S3 operations
"""

import fnmatch
import hashlib
import threading
from datetime import timezone
from pathlib import Path
from typing import Callable, Optional

try:
    import boto3
    from boto3.s3.transfer import TransferConfig
    from botocore.exceptions import ClientError, NoCredentialsError
    BOTO3_AVAILABLE = True
except ImportError:
    BOTO3_AVAILABLE = False

from core.backup_job import SYNC_TIMESTAMP, SYNC_MD5, SYNC_ALWAYS


class S3Manager:
    def __init__(self, aws_access_key: str = "", aws_secret_key: str = "",
                 region: str = "us-east-1"):
        self.aws_access_key  = aws_access_key
        self.aws_secret_key  = aws_secret_key
        self.region          = region
        self._client         = None
        self._cancel_flag    = threading.Event()
        self._default_bucket = ""

    def connect(self, test_bucket: str = "") -> tuple[bool, str]:
        """Establish S3 connection. Returns (success, message)."""
        if not BOTO3_AVAILABLE:
            return False, "boto3 not installed. Run: pip install boto3"
        try:
            kwargs = {"region_name": self.region}
            if self.aws_access_key and self.aws_secret_key:
                kwargs["aws_access_key_id"]     = self.aws_access_key
                kwargs["aws_secret_access_key"] = self.aws_secret_key
            self._client = boto3.client("s3", **kwargs)

            if test_bucket:
                self._client.list_objects_v2(Bucket=test_bucket, MaxKeys=1)
                return True, f"Connected — verified access to '{test_bucket}'"
            else:
                self._client.list_buckets()
                return True, "Connected successfully"

        except NoCredentialsError:
            return False, "No AWS credentials found. Configure keys or AWS CLI."
        except ClientError as e:
            code = e.response["Error"]["Code"]
            msg  = e.response["Error"]["Message"]
            if code in ("AccessDenied", "403") and not test_bucket:
                return False, (
                    "AccessDenied on ListAllMyBuckets — "
                    "enter your bucket name in 'Default Bucket' and retry."
                )
            return False, f"AWS error ({code}): {msg}"
        except Exception as e:
            return False, f"Connection failed: {str(e)}"

    def list_buckets(self) -> list[str]:
        if not self._client:
            return []
        try:
            response = self._client.list_buckets()
            return [b["Name"] for b in response.get("Buckets", [])]
        except ClientError as e:
            if e.response["Error"]["Code"] in ("AccessDenied", "403"):
                return [self._default_bucket] if self._default_bucket else []
            return []
        except Exception:
            return []

    def list_objects(self, bucket: str, prefix: str = "") -> list[dict]:
        if not self._client:
            return []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            objects = []
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    objects.append({
                        "key":           obj["Key"],
                        "size":          obj["Size"],
                        "last_modified": obj["LastModified"],
                        "etag":          obj["ETag"].strip('"'),
                    })
            return objects
        except Exception:
            return []

    def get_object_meta(self, bucket: str, key: str) -> Optional[dict]:
        """Return S3 object metadata (etag, last_modified) or None if not found."""
        try:
            resp = self._client.head_object(Bucket=bucket, Key=key)
            return {
                "etag":          resp["ETag"].strip('"'),
                "last_modified": resp["LastModified"],   # timezone-aware UTC datetime
            }
        except Exception:
            return None

    def file_md5(self, filepath: str) -> str:
        md5 = hashlib.md5()
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                md5.update(chunk)
        return md5.hexdigest()

    def _count_s3_objects(self, bucket: str, prefix: str) -> int:
        """Count real objects under a given S3 prefix.
        Excludes zero-byte folder placeholder objects (keys ending in /)."""
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            count = 0
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    # Skip folder placeholder objects
                    if not (obj["Key"].endswith("/") and obj["Size"] == 0):
                        count += 1
            return count
        except Exception:
            return -1

    def _is_excluded(self, filename: str, s3_key: str,
                     exclusions: list[str], max_key_length: int) -> bool:
        if max_key_length > 0 and len(s3_key) > max_key_length:
            return True
        for pattern in exclusions:
            if fnmatch.fnmatch(filename.lower(), pattern.lower()):
                return True
        return False

    def _should_skip(self, file_path: Path, bucket: str, s3_key: str,
                     sync_mode: str) -> bool:
        """
        Determine whether to skip uploading a file based on sync_mode.
        Returns True if the file should be skipped.
        """
        if sync_mode == SYNC_ALWAYS:
            return False

        meta = self.get_object_meta(bucket, s3_key)
        if meta is None:
            return False   # Not on S3 yet — must upload

        if sync_mode == SYNC_TIMESTAMP:
            # Skip if S3 LastModified is newer than or equal to local mtime
            local_mtime = file_path.stat().st_mtime
            # Convert S3 LastModified (UTC aware) to a UTC timestamp float
            s3_mtime = meta["last_modified"].astimezone(timezone.utc).timestamp()
            return s3_mtime >= local_mtime

        if sync_mode == SYNC_MD5:
            local_md5 = self.file_md5(str(file_path))
            return local_md5 == meta["etag"]

        return False

    def _collect_files(self, local_root: Path, base_prefix: str,
                       bucket: str, exclusions: list, max_key_length: int,
                       raw_folder_fast_check: bool,
                       fast_skipped: list, log_cb=None) -> list:
        """
        Recursively collect (file_path, s3_key) pairs to process.
        When raw_folder_fast_check is True, any subdirectory ending in .raw
        is fast-checked at any depth — if counts match, all its files are
        added to fast_skipped instead of the work list.
        """
        work = []
        try:
            entries = sorted(local_root.iterdir(), key=lambda p: p.name.lower())
        except PermissionError:
            return work

        for entry in entries:
            if entry.is_dir():
                child_prefix = f"{base_prefix}/{entry.name}"
                # Fast-check any .raw directory at any depth
                if raw_folder_fast_check and entry.suffix.lower() == ".raw":
                    all_raw_files = [f for f in entry.rglob("*") if f.is_file()]
                    local_count = len(all_raw_files)
                    s3_prefix_check = child_prefix + "/"
                    s3_count = self._count_s3_objects(bucket, s3_prefix_check)
                    if log_cb:
                        log_cb(
                            f"  .RAW CHECK  {entry.name}  local={local_count}  s3={s3_count}  prefix={s3_prefix_check}",
                            "info"
                        )
                    if s3_count == local_count:
                        fast_skipped.extend(all_raw_files)
                    else:
                        # counts differ — recurse normally to find missing files
                        work.extend(self._collect_files(
                            entry, child_prefix, bucket, exclusions,
                            max_key_length, raw_folder_fast_check, fast_skipped, log_cb
                        ))
                else:
                    work.extend(self._collect_files(
                        entry, child_prefix, bucket, exclusions,
                        max_key_length, raw_folder_fast_check, fast_skipped, log_cb
                    ))
            elif entry.is_file():
                s3_key = f"{base_prefix}/{entry.name}".replace("\\", "/")
                if not self._is_excluded(entry.name, s3_key, exclusions, max_key_length):
                    work.append((entry, s3_key))
        return work

    def backup_folders(self, local_paths: list, bucket: str, prefix: str = "",
                       sync_mode: str = SYNC_TIMESTAMP,
                       exclusions: list[str] = None,
                       max_key_length: int = 255,
                       raw_folder_fast_check: bool = False,
                       progress_cb: Optional[Callable] = None,
                       log_cb: Optional[Callable] = None) -> dict:
        """
        Sync multiple local folders to S3. Each folder lands at bucket root
        (or under prefix) mirroring local structure.
        .raw folders at any depth are fast-checked by file count when enabled.
        Returns stats: {uploaded, skipped, excluded, failed, total}
        """
        self._cancel_flag.clear()
        exclusions = exclusions or []
        stats = {"uploaded": 0, "skipped": 0, "excluded": 0, "failed": 0, "total": 0}

        config = TransferConfig(
            multipart_threshold=1024 * 25,
            max_concurrency=10,
            multipart_chunksize=1024 * 25,
            use_threads=True
        ) if BOTO3_AVAILABLE else None

        for local_path in local_paths:
            local_root  = Path(local_path)
            folder_name = local_root.name
            base_prefix = f"{prefix.rstrip('/')}/{folder_name}" if prefix else folder_name

            if not local_root.exists():
                if log_cb:
                    log_cb(f"ERROR: Path does not exist: {local_path}", "error")
                continue

            if log_cb:
                log_cb(f"── Syncing {folder_name}  (fast-check .raw: {raw_folder_fast_check})", "info")

            # Collect files to process, fast-skipping .raw dirs at any depth
            fast_skipped = []
            work = self._collect_files(
                local_root, base_prefix, bucket, exclusions,
                max_key_length, raw_folder_fast_check, fast_skipped, log_cb
            )

            total_this_folder = len(work) + len(fast_skipped)
            stats["total"]   += total_this_folder
            stats["skipped"] += len(fast_skipped)

            if fast_skipped and log_cb:
                log_cb(
                    f"  FAST-SKIP  {len(fast_skipped)} files in .raw folders (counts matched)",
                    "skip"
                )

            processed_offset = stats["uploaded"] + stats["skipped"] +                                stats["excluded"] + stats["failed"]

            for i, (file_path, s3_key) in enumerate(work):
                if self._cancel_flag.is_set():
                    if log_cb:
                        log_cb("Sync cancelled by user.", "warning")
                    return stats

                try:
                    if self._should_skip(file_path, bucket, s3_key, sync_mode):
                        stats["skipped"] += 1
                        if log_cb:
                            log_cb(f"  SKIP  {s3_key}", "skip")
                    else:
                        self._client.upload_file(
                            str(file_path), bucket, s3_key,
                            Config=config
                        )
                        stats["uploaded"] += 1
                        if log_cb:
                            log_cb(f"  UP    {s3_key}", "success")

                except Exception as e:
                    stats["failed"] += 1
                    if log_cb:
                        log_cb(f"  FAIL  {s3_key} — {e}", "error")

                if progress_cb:
                    done = processed_offset + len(fast_skipped) + i + 1
                    progress_cb(done, stats["total"])

        return stats

    def backup_folder(self, local_path: str, bucket: str, prefix: str = "",
                      sync_mode: str = SYNC_TIMESTAMP,
                      exclusions: list[str] = None,
                      max_key_length: int = 255,
                      progress_cb: Optional[Callable] = None,
                      log_cb: Optional[Callable] = None) -> dict:
        """Single folder convenience wrapper around backup_folders."""
        return self.backup_folders(
            [local_path], bucket, prefix, sync_mode,
            exclusions, max_key_length, progress_cb, log_cb
        )

    def cancel(self):
        self._cancel_flag.set()

    def verify_backup(self, local_path: str, bucket: str, prefix: str = "",
                      log_cb: Optional[Callable] = None) -> dict:
        stats       = {"verified": 0, "missing": 0, "mismatch": 0, "total": 0}
        local_root  = Path(local_path)
        folder_name = local_root.name
        base_prefix = f"{prefix.rstrip('/')}/{folder_name}" if prefix else folder_name
        all_files   = [f for f in local_root.rglob("*") if f.is_file()]
        stats["total"] = len(all_files)

        for file_path in all_files:
            relative = file_path.relative_to(local_root)
            s3_key   = f"{base_prefix}/{relative}".replace("\\", "/")
            meta     = self.get_object_meta(bucket, s3_key)

            if not meta:
                stats["missing"] += 1
                if log_cb:
                    log_cb(f"  MISS  {s3_key}", "error")
            else:
                local_md5 = self.file_md5(str(file_path))
                if local_md5 == meta["etag"]:
                    stats["verified"] += 1
                    if log_cb:
                        log_cb(f"  OK    {s3_key}", "success")
                else:
                    stats["mismatch"] += 1
                    if log_cb:
                        log_cb(f"  DIFF  {s3_key}", "warning")

        return stats