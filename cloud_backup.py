# -*- coding: utf-8 -*-
"""百度网盘 JSON 备份服务。独立于 Kivy UI 和正式 SQLite 数据库。"""

import hashlib
import json
import os
import secrets
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import certifi

from datetime import datetime, timezone
from pathlib import Path


EXPECTED_FOLDER = "/apps/课程管家"
DEFAULT_APP_KEY = "fDW3hgdpPiGQxpkkeyLyVf1knB7iD08J"


def backup_filename(now=None):
    return (now or datetime.now()).strftime("课程日历备份_%Y-%m-%d_%H%M%S.json")


def is_backup_name(name):
    if not isinstance(name, str) or "/" in name or chr(92) in name:
        return False
    stem, ext = os.path.splitext(name)
    return ext.lower() == ".json" and (stem == "course_backup" or
            stem.startswith(("course_backup_", "课程日历备份_")))


def cloud_folder(value):
    folder = value.strip().rstrip("/")
    if not folder.startswith("/apps/") or any(part in ("", ".", "..") for part in folder.split("/")[2:]):
        raise CloudBackupError("请填写有效的百度网盘应用目录。")
    return folder


USER_AGENT = "CourseManager/1.0 (Baidu Netdisk API)"


def _open_url(request, timeout):
    """使用 certifi CA 证书验证 HTTPS 服务器。"""
    context = ssl.create_default_context(cafile=certifi.where())
    return urllib.request.urlopen(
        request,
        timeout=timeout,
        context=context
    )

FILE_API = "https://pan.baidu.com/rest/2.0/xpan/file"
UPLOAD_API = "https://d.pcs.baidu.com/rest/2.0/pcs/superfile2"
MULTIMEDIA_API = "https://pan.baidu.com/rest/2.0/xpan/multimedia"

DEFAULT_TOKEN_URL = "https://pan.baidu.com/xpan/oauth/code2token"
DEFAULT_REFRESH_URL = "https://pan.baidu.com/xpan/oauth/refreshtoken"


def serialize_backup_data(records, templates, holidays, created_at,
                          calendar_events=None, calendar_event_exceptions=None):
    """将课程和配置序列化为 App 使用的 JSON 备份格式。"""
    data = {
        "backup_version": 3,
        "calendar_events": [] if calendar_events is None else calendar_events,
        "calendar_event_exceptions": [] if calendar_event_exceptions is None else calendar_event_exceptions,
        "created_at": created_at,
        "records": records,
        "templates": templates,
        "holidays": holidays,
    }
    from restore_validation import validate_backup
    validate_backup(data)
    return json.dumps(
        data,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")


class CloudBackupError(Exception):
    """云端备份操作异常。"""


class CloudBackupClient:
    @staticmethod
    def defaults():
        return {
            "client_id": DEFAULT_APP_KEY, "client_secret": "",
            "redirect_uri": "https://pan.baidu.com/union/oauth/authSuccess",
            "authorize_url": "https://pan.baidu.com/union/oauth/authorize",
            "token_url": DEFAULT_TOKEN_URL, "refresh_url": DEFAULT_REFRESH_URL,
            "app_folder": EXPECTED_FOLDER,
        }

    @classmethod
    def load_config(cls, path):
        data = cls.defaults()
        if Path(path).exists():
            data.update(cls._read_json(path))
        data["client_id"] = data.get("client_id") or DEFAULT_APP_KEY
        data["app_folder"] = cloud_folder(data.get("app_folder") or EXPECTED_FOLDER)
        return data

    @classmethod
    def save_config(cls, config_path, client_id, client_secret="", app_folder=None):
        config = cls.load_config(config_path)
        client_id = client_id.strip() or DEFAULT_APP_KEY
        if config["client_id"] != client_id:
            config = cls.defaults()
        config.update(client_id=client_id,
                      client_secret=client_secret.strip() or config.get("client_secret", ""),
                      app_folder=cloud_folder(app_folder or config["app_folder"]))
        cls._save_secure_json(config_path, config)
        return config

    @classmethod
    def reset_config(cls, path):
        config = cls.defaults()
        old = cls.load_config(path)
        if old["client_id"] == DEFAULT_APP_KEY:
            config["client_secret"] = old.get("client_secret", "")
        cls._save_secure_json(path, config)
        return config

    def build_authorize_url(self, state_path):
        """生成新版百度网盘目录授权链接，并保存一次性 state。"""
        state = secrets.token_urlsafe(32)

        state_data = {
            "state": state,
            "client_id": self.config["client_id"],
            "redirect_uri": self.config["redirect_uri"]
        }

        self._save_secure_json(state_path, state_data)

        params = urllib.parse.urlencode({
            "client_id": self.config["client_id"],
            "redirect_uri": self.config["redirect_uri"],
            "state": state,
            "show_dir": "1"
        })

        return self.config["authorize_url"] + "?" + params

    def exchange_code(self, code, returned_state, state_path):
        """校验授权状态，交换 Token 并安全保存。"""
        state_path = Path(state_path)

        if not state_path.exists():
            raise CloudBackupError("授权状态不存在，请重新发起百度网盘授权。")

        state_data = self._read_json(state_path)

        expected_state = state_data.get("state")
        if not expected_state or not secrets.compare_digest(
            str(returned_state).strip(),
            str(expected_state)
        ):
            raise CloudBackupError("state 校验失败，拒绝交换 Token。")

        if state_data.get("client_id") != self.config["client_id"]:
            raise CloudBackupError("授权状态与当前 AppKey 不匹配，请重新授权。")

        if state_data.get("redirect_uri") != self.config["redirect_uri"]:
            raise CloudBackupError("授权回调地址不一致，请重新授权。")

        code = urllib.parse.unquote(str(code).strip())
        if not code:
            raise CloudBackupError("授权码不能为空。")

        self._require_secret()
        payload = {
            "client_id": self.config["client_id"],
            "client_secret": self.config["client_secret"],
            "code": code,
            "redirect_uri": self.config["redirect_uri"],
            "state": expected_state
        }

        request = urllib.request.Request(
            self.config.get("token_url", DEFAULT_TOKEN_URL),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT
            },
            method="POST"
        )

        try:
            with _open_url(request, timeout=30) as response:
                result = self._response_json(response.read())

        except urllib.error.HTTPError as exc:
            try:
                error = self._response_json(exc.read())
            except CloudBackupError:
                error = {}

            raise CloudBackupError(
                "百度网盘授权失败（HTTP {}，错误码 {}）：{}".format(
                    exc.code,
                    error.get("errno", "未知"),
                    error.get("errmsg", "请检查授权码或重新授权")
                )
            )

        except urllib.error.URLError as exc:
            reason = exc.reason
            detail = "{}: {}".format(type(reason).__name__, reason)
            raise CloudBackupError("交换 Token 网络错误：{}".format(detail))
        except (TimeoutError, OSError) as exc:
            detail = "{}: {}".format(type(exc).__name__, exc)
            raise CloudBackupError("交换 Token 网络错误：{}".format(detail))

        if result.get("errno") != 0:
            raise CloudBackupError(
                "百度网盘授权失败，错误码：{}".format(
                    result.get("errno", "未知")
                )
            )

        access = result.get("access_token")
        refresh = result.get("refresh_token")
        expires = result.get("expires_in")

        if not isinstance(access, str) or not access:
            raise CloudBackupError("授权响应缺少 Access Token。")

        if not isinstance(refresh, str) or not refresh:
            raise CloudBackupError("授权响应缺少 Refresh Token。")

        if not isinstance(expires, (int, float)) or expires <= 0:
            raise CloudBackupError("授权响应中的 Token 有效期无效。")

        paths = result.get("authorized_paths", [])
        if not isinstance(paths, list) or self.folder not in paths:
            raise CloudBackupError("授权范围不包含课程管家应用目录，请重新授权。")

        token_data = {
            "access_token": access,
            "refresh_token": refresh,
            "expires_in": expires,
            "scope": result.get("scope", ""),
            "authorized_paths": paths,
            "server_time": result.get("server_time"),
            "refreshed_at": datetime.now(timezone.utc).isoformat()
        }

        # 先安全保存凭证，成功后才删除一次性授权状态。
        self._save_secure_json(self.token_path, token_data)
        state_path.unlink(missing_ok=True)

        return {
            "authorized_path_count": len(paths),
            "expires_in": expires
        }

    def __init__(self, config_path, token_path, timeout=60):
        self.config_path = Path(config_path)
        self.token_path = Path(token_path)
        self.timeout = timeout

        self.config = self.load_config(self.config_path)
        self.folder = self.config["app_folder"]
        self._validate_config()

    @staticmethod
    def _read_json(path):
        try:
            with Path(path).open("r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            raise CloudBackupError("缺少云端配置或凭证文件。")
        except (OSError, ValueError):
            raise CloudBackupError("云端配置或凭证文件无法读取。")

        if not isinstance(data, dict):
            raise CloudBackupError("配置文件格式错误。")

        return data

    def _validate_config(self):
        if not self.config.get("client_id"):
            raise CloudBackupError("尚未配置百度网盘 AppKey。")

    def _require_secret(self):
        if not self.config.get("client_secret"):
            raise CloudBackupError("完成授权或刷新凭证前，请在网盘设置中填写对应的 SecretKey。")

    @staticmethod
    def _save_secure_json(path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        fd, temp_path = tempfile.mkstemp(dir=str(path.parent))

        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)

            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_path, str(path))

            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    def _read_token(self):
        token = self._read_json(self.token_path)

        if not token.get("access_token"):
            raise CloudBackupError("百度网盘凭证缺少 Access Token。")

        paths = token.get("authorized_paths", [])
        if not isinstance(paths, list) or self.folder not in paths:
            raise CloudBackupError("百度网盘凭证未授权课程管家目录。")

        return token

    @staticmethod
    def _response_json(response):
        try:
            result = json.loads(response.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise CloudBackupError("百度网盘返回了无法识别的数据。")

        if not isinstance(result, dict):
            raise CloudBackupError("百度网盘返回格式异常。")

        return result

    def _request_json(self, url, data=None, headers=None):
        request_headers = {"User-Agent": USER_AGENT}
        if headers:
            request_headers.update(headers)

        request = urllib.request.Request(
            url,
            data=data,
            headers=request_headers,
            method="POST" if data is not None else "GET"
        )

        try:
            with _open_url(request, timeout=self.timeout) as response:
                return self._response_json(response.read())

        except urllib.error.HTTPError as exc:
            try:
                result = self._response_json(exc.read())
            except CloudBackupError:
                result = {}

            raise CloudBackupError(
                "百度网盘请求失败（HTTP {}，错误码 {}）：{}".format(
                    exc.code,
                    result.get("errno", "未知"),
                    result.get("errmsg", "请检查网络或稍后重试")
                )
            )

        except (urllib.error.URLError, TimeoutError, OSError):
            raise CloudBackupError("连接百度网盘失败，请检查网络后重试。")

    def _request_bytes(self, url):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT}
        )

        try:
            with _open_url(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raise CloudBackupError(
                "下载云端文件失败（HTTP {}）。".format(exc.code)
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            raise CloudBackupError("下载云端文件时网络连接失败。")

    def _token_needs_refresh(self, token):
        expires_in = token.get("expires_in")
        server_time = token.get("server_time")

        try:
            expires_in = float(expires_in)
            server_time = float(server_time)

            if expires_in > 0 and server_time > 0:
                return time.time() >= server_time + expires_in - 300
        except (TypeError, ValueError):
            pass

        refreshed_at = token.get("refreshed_at")
        if refreshed_at:
            try:
                refreshed = datetime.fromisoformat(
                    refreshed_at.replace("Z", "+00:00")
                )
                if refreshed.tzinfo is None:
                    refreshed = refreshed.replace(tzinfo=timezone.utc)

                return (
                    datetime.now(timezone.utc) - refreshed
                ).total_seconds() >= float(expires_in) - 300
            except (TypeError, ValueError):
                pass

        # 没有可靠的过期时间时，不主动消耗 refresh_token。
        return False

    def _refresh_token(self, old_token):
        refresh_token = old_token.get("refresh_token")
        if not refresh_token:
            raise CloudBackupError("凭证缺少 Refresh Token，请重新授权百度网盘。")

        refresh_url = self.config.get(
            "refresh_url", DEFAULT_REFRESH_URL
        )

        self._require_secret()
        payload = {
            "client_id": self.config["client_id"],
            "client_secret": self.config["client_secret"],
            "refresh_token": refresh_token
        }

        request = urllib.request.Request(
            refresh_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT
            },
            method="POST"
        )

        try:
            with _open_url(request, timeout=30) as response:
                result = self._response_json(response.read())
        except urllib.error.HTTPError as exc:
            try:
                error = self._response_json(exc.read())
            except CloudBackupError:
                error = {}

            raise CloudBackupError(
                "百度网盘 Token 刷新失败（HTTP {}，错误码 {}）：{}".format(
                    exc.code,
                    error.get("errno", "未知"),
                    error.get("errmsg", "请重新授权")
                )
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            raise CloudBackupError("Token 刷新时网络连接失败。")

        if result.get("errno") != 0:
            raise CloudBackupError(
                "百度网盘 Token 刷新失败，错误码：{}".format(
                    result.get("errno", "未知")
                )
            )

        access = result.get("access_token")
        refresh = result.get("refresh_token")
        expires = result.get("expires_in")

        if not isinstance(access, str) or not access:
            raise CloudBackupError("Token 刷新响应缺少 Access Token。")

        if not isinstance(refresh, str) or not refresh:
            raise CloudBackupError("Token 刷新响应缺少 Refresh Token。")

        if not isinstance(expires, (int, float)) or expires <= 0:
            raise CloudBackupError("Token 刷新响应中的有效期无效。")

        paths = result.get("authorized_paths", old_token.get("authorized_paths", []))
        if not isinstance(paths, list) or self.folder not in paths:
            raise CloudBackupError("刷新后的凭证没有课程管家目录权限。")

        new_token = {
            "access_token": access,
            "refresh_token": refresh,
            "expires_in": expires,
            "scope": result.get("scope", old_token.get("scope", "")),
            "authorized_paths": paths,
            "server_time": result.get("server_time"),
            "refreshed_at": datetime.now(timezone.utc).isoformat()
        }

        # Refresh Token 是一次性的，必须立即保存新凭证。
        self._save_secure_json(self.token_path, new_token)
        return new_token

    def _get_valid_token(self):
        token = self._read_token()

        if self._token_needs_refresh(token):
            token = self._refresh_token(token)

        return token

    def _api_json(self, url_builder, data=None, headers=None):
        token = self._get_valid_token()

        for attempt in range(2):
            url = url_builder(token["access_token"])
            result = self._request_json(url, data=data, headers=headers)

            if result.get("errno", 0) == 0:
                return result

            # 百度常见 Access Token 失效错误码。
            if attempt == 0 and result.get("errno") in (110, 111, 20040):
                token = self._refresh_token(token)
                continue

            raise CloudBackupError(
                "百度网盘接口错误（{}）：{}".format(
                    result.get("errno", "未知"),
                    result.get("errmsg", "操作失败")
                )
            )

        raise CloudBackupError("百度网盘请求失败，请重新授权后重试。")

    def list_backups(self, page_size=100):
        """列出应用目录中的 JSON 备份，按修改时间倒序。"""

        limit = max(1, min(int(page_size), 1000))
        offset = 0
        backups, seen = [], set()

        def build_url(access_token):
            params = urllib.parse.urlencode(dict(method="list", access_token=access_token,
                dir=self.folder, order="time", desc=1, start=offset, limit=limit, web=0, folder=0))
            return FILE_API + "?" + params

        previous = None
        while True:
            files = self._api_json(build_url).get("list", [])
            if not isinstance(files, list):
                raise CloudBackupError("百度网盘文件列表格式异常。")
            if files == previous:
                break
            for item in files:
                if not isinstance(item, dict) or item.get("isdir") == 1:
                    continue
                name = item.get("server_filename")
                fs_id = item.get("fs_id")
                if not is_backup_name(name) or fs_id is None or str(fs_id) in seen:
                    continue
                seen.add(str(fs_id))
                backups.append(dict(name=name, fs_id=str(fs_id), size=item.get("size", 0),
                                    mtime=item.get("local_mtime", item.get("server_mtime", 0))))
            if len(files) < limit:
                break
            previous = files
            offset += len(files)
        return backups

    def upload_bytes(self, content, filename):
        """上传 JSON 字节内容，返回文件名、FS ID、大小和 MD5。"""

        if not isinstance(content, bytes) or not content:
            raise CloudBackupError("备份内容为空或格式错误。")

        filename = Path(filename).name
        if not filename.lower().endswith(".json"):
            raise CloudBackupError("云端备份文件必须使用 JSON 扩展名。")

        remote_path = self.folder + "/" + filename
        file_size = len(content)
        file_md5 = hashlib.md5(content).hexdigest()

        def precreate_url(access_token):
            return FILE_API + "?" + urllib.parse.urlencode({
                "method": "precreate",
                "access_token": access_token
            })

        precreate_form = urllib.parse.urlencode({
            "path": remote_path,
            "size": file_size,
            "isdir": 0,
            "autoinit": 1,
            "block_list": json.dumps([file_md5]),
            "rtype": 1
        }).encode("utf-8")

        precreate = self._api_json(
            precreate_url,
            data=precreate_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )

        upload_id = precreate.get("uploadid")
        if not upload_id:
            raise CloudBackupError("百度网盘预创建响应缺少 uploadid。")

        boundary = "----CourseManager" + uuid.uuid4().hex

        body = bytearray()
        body.extend(("--" + boundary + "\r\n").encode("utf-8"))
        body.extend(
            ('Content-Disposition: form-data; name="file"; filename="backup.json"\r\n').encode("utf-8")
        )
        body.extend(b"Content-Type: application/json\r\n\r\n")
        body.extend(content)
        body.extend(b"\r\n")
        body.extend(("--" + boundary + "--\r\n").encode("utf-8"))

        def upload_url(access_token):
            return UPLOAD_API + "?" + urllib.parse.urlencode({
                "method": "upload",
                "access_token": access_token,
                "type": "tmpfile",
                "path": remote_path,
                "uploadid": upload_id,
                "partseq": "0"
            })

        uploaded = self._api_json(
            upload_url,
            data=bytes(body),
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary}
        )

        uploaded_md5 = uploaded.get("md5")
        if not uploaded_md5:
            raise CloudBackupError("百度网盘分片上传响应缺少 MD5。")

        def create_url(access_token):
            return FILE_API + "?" + urllib.parse.urlencode({
                "method": "create",
                "access_token": access_token
            })

        create_form = urllib.parse.urlencode({
            "path": remote_path,
            "size": file_size,
            "isdir": 0,
            "uploadid": upload_id,
            "block_list": json.dumps([uploaded_md5]),
            "rtype": 1
        }).encode("utf-8")

        created = self._api_json(
            create_url,
            data=create_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )

        fs_id = created.get("fs_id")
        if fs_id is None:
            raise CloudBackupError("文件上传完成，但百度没有返回 FS ID。")

        return {
            "name": created.get("path", remote_path).rsplit("/", 1)[-1],
            "fs_id": str(fs_id),
            "size": created.get("size", file_size),
            "md5": file_md5
        }

    def download_bytes(self, fs_id):
        """下载指定 FS ID 的文件，返回原始字节。"""

        try:
            fs_id = int(fs_id)
        except (TypeError, ValueError):
            raise CloudBackupError("云端文件 ID 格式错误。")

        if fs_id <= 0:
            raise CloudBackupError("云端文件 ID 无效。")

        def metadata_url(access_token):
            params = urllib.parse.urlencode({
                "method": "filemetas",
                "access_token": access_token,
                "fsids": json.dumps([fs_id]),
                "dlink": 1,
                "path": self.folder
            })
            return MULTIMEDIA_API + "?" + params

        result = self._api_json(metadata_url)
        files = result.get("list", [])

        if not files:
            raise CloudBackupError("云端没有找到指定备份文件。")

        remote = files[0]

        if int(remote.get("fs_id", -1)) != fs_id:
            raise CloudBackupError("百度返回的文件 ID 与请求不一致。")

        name = remote.get("server_filename") or remote.get("filename", "")
        if not is_backup_name(name):
            raise CloudBackupError("所选文件不是课程管家 JSON 备份。")

        dlink = remote.get("dlink")
        if not dlink:
            raise CloudBackupError("百度网盘没有返回文件下载地址。")

        separator = "&" if "?" in dlink else "?"
        download_url = dlink + separator + urllib.parse.urlencode({
            "access_token": self._get_valid_token()["access_token"]
        })

        content = self._request_bytes(download_url)

        if not content:
            raise CloudBackupError("下载的备份文件为空。")

        return content

    def download_to(self, fs_id, destination):
        """下载文件到指定路径，采用临时文件原子替换。"""

        content = self.download_bytes(fs_id)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        fd, temp_path = tempfile.mkstemp(dir=str(destination.parent))

        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_path, str(destination))

        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

        return destination
