"""Official Justapedia MediaWiki API client with Cloudflare-safe transport, rate limiting, and auth."""
import time
import threading
from typing import Any, Dict, List, Optional, Tuple
from curl_cffi import requests

from sports_bot.config import get_settings


class JustapediaClient:
    def __init__(self, cookies: Optional[Dict[str, str]] = None):
        self.settings = get_settings()
        self.api_url = self.settings.justapedia_api_url
        self._lock = threading.Lock()
        self._last_request_ts = 0.0
        self._min_interval = 0.35  # Respectful rate limiting (~2.8 req/s max)
        self._session = requests.Session(impersonate="chrome124")
        self._logged_in_user: Optional[str] = None
        if cookies:
            for k, v in cookies.items():
                if k and v:
                    self._session.cookies.set(k, v)

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request_ts = time.monotonic()

    def request(
        self,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        retries: int = 3,
    ) -> Dict[str, Any]:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://justapedia.org",
            "Referer": "https://justapedia.org/",
        }
        last_err: Optional[Exception] = None
        for attempt in range(retries):
            self._throttle()
            try:
                if method.upper() == "POST":
                    resp = self._session.post(
                        self.api_url, params=params, data=data, headers=headers, timeout=30
                    )
                else:
                    resp = self._session.get(
                        self.api_url, params=params, headers=headers, timeout=30
                    )
                if resp.status_code in (429, 502, 503, 504):
                    time.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                if "error" in payload and payload["error"].get("code") == "maxlag":
                    time.sleep(5)
                    continue
                return payload
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Justapedia API request failed: {last_err}")

    def login_with_credentials(self, username: Optional[str] = None, password: Optional[str] = None) -> Tuple[bool, str]:
        user = username or self.settings.justapedia_bot_username
        pwd = password or self.settings.justapedia_bot_password
        if not user or not pwd:
            return False, "Missing Justapedia bot credentials in environment."

        token_resp = self.request(
            "GET",
            params={"action": "query", "meta": "tokens", "type": "login", "format": "json"},
        )
        lgtoken = token_resp.get("query", {}).get("tokens", {}).get("logintoken")
        if not lgtoken:
            return False, "Failed to obtain MediaWiki login token."

        login_resp = self.request(
            "POST",
            data={
                "action": "login",
                "lgname": user,
                "lgpassword": pwd,
                "lgtoken": lgtoken,
                "format": "json",
            },
        )
        res = login_resp.get("login", {})
        if res.get("result") == "Success":
            self._logged_in_user = res.get("lgusername", user)
            return True, f"Authenticated as {self._logged_in_user}"
        return False, res.get("reason") or res.get("result") or "Login failed"

    def get_userinfo(self) -> Dict[str, Any]:
        resp = self.request(
            "GET",
            params={"action": "query", "meta": "userinfo", "uiprop": "groups|rights", "format": "json"},
        )
        return resp.get("query", {}).get("userinfo", {})

    def get_csrf_token(self) -> str:
        resp = self.request(
            "GET",
            params={"action": "query", "meta": "tokens", "type": "csrf", "format": "json"},
        )
        token = resp.get("query", {}).get("tokens", {}).get("csrftoken", "")
        if not token or token == "+\\":
            raise RuntimeError("Not authenticated: CSRF token unavailable or anonymous.")
        return token

    def get_page(self, title: str) -> Dict[str, Any]:
        resp = self.request(
            "GET",
            params={
                "action": "query",
                "prop": "revisions|pageprops|categories",
                "titles": title,
                "rvslots": "*",
                "rvprop": "content|ids|timestamp",
                "ppprop": "wikibase_item",
                "cllimit": 30,
                "format": "json",
            },
        )
        pages = resp.get("query", {}).get("pages", {})
        if not pages:
            return {"exists": False, "title": title}
        page = next(iter(pages.values()))
        pid = page.get("pageid", -1)
        if "missing" in page or pid <= 0:
            return {"exists": False, "title": title, "pageid": -1}
        rev = (page.get("revisions") or [{}])[0]
        wikitext = rev.get("slots", {}).get("main", {}).get("*", "") or rev.get("*", "")
        return {
            "exists": True,
            "pageid": pid,
            "title": page.get("title", title),
            "revid": rev.get("revid"),
            "timestamp": rev.get("timestamp"),
            "wikitext": wikitext,
            "wikidata_qid": (page.get("pageprops") or {}).get("wikibase_item"),
            "categories": [c.get("title", "") for c in page.get("categories", [])],
        }

    def get_template_transclusions(
        self, template_title: str, limit: int = 25, eicontinue: Optional[str] = None
    ) -> Tuple[List[str], Optional[str]]:
        params: Dict[str, Any] = {
            "action": "query",
            "list": "embeddedin",
            "eititle": template_title if template_title.startswith("Template:") else f"Template:{template_title}",
            "einamespace": 0,
            "eilimit": min(limit, 50),
            "format": "json",
        }
        if eicontinue:
            params["eicontinue"] = eicontinue
        resp = self.request("GET", params=params)
        titles = [item["title"] for item in resp.get("query", {}).get("embeddedin", [])]
        next_tok = resp.get("continue", {}).get("eicontinue")
        return titles, next_tok

    def get_category_members(
        self, category_title: str, limit: int = 25, cmcontinue: Optional[str] = None
    ) -> Tuple[List[str], Optional[str]]:
        params: Dict[str, Any] = {
            "action": "query",
            "list": "categorymembers",
            "cmtitle": category_title if category_title.startswith("Category:") else f"Category:{category_title}",
            "cmnamespace": 0,
            "cmtype": "page",
            "cmlimit": min(limit, 50),
            "format": "json",
        }
        if cmcontinue:
            params["cmcontinue"] = cmcontinue
        resp = self.request("GET", params=params)
        titles = [item["title"] for item in resp.get("query", {}).get("categorymembers", [])]
        next_tok = resp.get("continue", {}).get("cmcontinue")
        return titles, next_tok

    def edit_page(
        self,
        title: str,
        text: str,
        summary: str,
        basetimestamp: Optional[str] = None,
        minor: bool = True,
        bot: bool = True,
    ) -> Dict[str, Any]:
        csrf = self.get_csrf_token()
        data: Dict[str, Any] = {
            "action": "edit",
            "title": title,
            "text": text,
            "summary": summary,
            "token": csrf,
            "format": "json",
            "assert": "user",
            "maxlag": 5,
        }
        if basetimestamp:
            data["basetimestamp"] = basetimestamp
        if minor:
            data["minor"] = "1"
        if bot:
            data["bot"] = "1"
        resp = self.request("POST", data=data)
        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(f"MediaWiki edit error [{err.get('code')}]: {err.get('info')}")
        return resp.get("edit", {})
