import time
from typing import Any, Dict, Optional, List, Set
import requests

# importer.py
# Universalis API helper
# GitHub Copilot



class UniversalisImporter:
    """
    Minimal Universalis API client.
    Base URL defaults to https://universalis.app/api but can be changed.

        Usage:
            client = UniversalisImporter()
            # server IDs are integers returned by `get_servers()`; use the helper to map names:
            # server_id = client.get_server_id_by_name("Spriggan")
            # resp = client.get_item(server_id, 16767)           # example: /v2/{serverId}/{itemId}
            resp = client.fetch("v2/some/other/endpoint", {})   # arbitrary endpoint under base
    """

    def __init__(self, base_url: str = "https://universalis.app/api", timeout: int = 10):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "UniversalisImporter/1.0"})
        # cached set of marketable item IDs for the process lifetime
        self._marketable_cache: Optional[Set[int]] = None

    def _build_url(self, path: str) -> str:
        path = path.lstrip("/")
        return f"{self.base_url}/{path}"

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self._build_url(path)
        params = params or {}
        attempt = 0
        while True:
            attempt += 1
            resp = self.session.get(url, params=params, timeout=self.timeout)
            if resp.status_code == 429 and attempt <= 5:
                # rate limited: back off and retry
                backoff = 1 + attempt * 2
                time.sleep(backoff)
                continue
            resp.raise_for_status()
            # assume JSON responses (Universalis is JSON)
            return resp.json()

    # Generic fetch for arbitrary paths (full or relative to base)
    def fetch(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Fetch an arbitrary API path. Give either a full path like 'v2/world/item'
        or a path starting with '/'.
        """
        return self._get(path, params)

    # Common Universalis endpoints (patterns used by the API docs)
    def get_item(self, world: int, item_id: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/{world}/{itemId}
        `world` is the numeric server ID returned by `get_servers()`.
        """
        # Ensure item is marketable before requesting
        marketable = self.get_marketable_items()
        if item_id not in marketable:
            raise ValueError("item not marketable or doesnt exist")

        return self._get(f"v2/{world}/{item_id}", params)

    def get_history(self, world: int, item_id: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/history/{world}/{itemId}
        `world` is the numeric server ID returned by `get_servers()`.
        """
        return self._get(f"v2/history/{world}/{item_id}", params)

    def get_listings(self, world: int, item_id: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/listings/{world}/{itemId}
        (some deployments expose listings separately)
        """
        return self._get(f"v2/listings/{world}/{item_id}", params)

    def get_stats(self, world: int, item_id: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/statistics/{world}/{itemId}
        `world` is the numeric server ID returned by `get_servers()`.
        """
        return self._get(f"v2/statistics/{world}/{item_id}", params)

    def get_worlds(self, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/worlds
        """
        return self._get("v2/worlds", params)

    def get_available_data_centers(self, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/data-centers
        Returns data center entries; each usually contains `name` and `worlds` (list of world IDs).
        """
        return self._get("v2/data-centers", params)

    def make_master_server_list(self) -> list:
        """
        Merge `get_worlds()` with `get_available_data_centers()`.

        For each data-center dict returned by `get_available_data_centers()`, replace the
        integer IDs in the `worlds` list with the full world dict entries from `get_worlds()`.
        Returns a list of data-center dicts with expanded `worlds`.
        """
        worlds_resp = self.get_worlds()
        dcs_resp = self.get_available_data_centers()

        # Normalize worlds list from possible response shapes
        worlds_list = []
        if isinstance(worlds_resp, list):
            worlds_list = worlds_resp
        elif isinstance(worlds_resp, dict):
            for key in ("worlds", "data", "items"):
                if key in worlds_resp and isinstance(worlds_resp[key], list):
                    worlds_list = worlds_resp[key]
                    break
            else:
                if "id" in worlds_resp and "name" in worlds_resp:
                    worlds_list = [worlds_resp]

        # Build id -> world dict map
        world_map = {}
        for w in worlds_list:
            if isinstance(w, dict) and w.get("id") is not None:
                try:
                    world_map[int(w["id"]) ] = w
                except Exception:
                    continue

        # Normalize datacenters list
        dcs_list = []
        if isinstance(dcs_resp, list):
            dcs_list = dcs_resp
        elif isinstance(dcs_resp, dict):
            for key in ("data", "items", "availableDataCenters", "available_data_centers"):
                if key in dcs_resp and isinstance(dcs_resp[key], list):
                    dcs_list = dcs_resp[key]
                    break
            else:
                if isinstance(dcs_resp, dict) and "name" in dcs_resp and "worlds" in dcs_resp:
                    dcs_list = [dcs_resp]

        master = []
        for dc in dcs_list:
            new_dc = dict(dc) if isinstance(dc, dict) else {"name": str(dc)}
            raw_worlds = []
            if isinstance(dc, dict) and isinstance(dc.get("worlds"), list):
                raw_worlds = dc.get("worlds")
            elif isinstance(dc, list):
                raw_worlds = dc

            expanded = []
            for wid in raw_worlds:
                try:
                    wid_int = int(wid)
                except Exception:
                    # skip non-integer world identifiers
                    continue
                # only include worlds we have full data for
                if wid_int in world_map:
                    expanded.append(world_map[wid_int])

            new_dc["worlds"] = expanded
            master.append(new_dc)

        return master

    def get_marketable_items(self, params: Optional[Dict[str, Any]] = None) -> Set[int]:
        """
        GET /v2/marketable

        Returns a set of marketable item IDs and caches the result for the
        lifetime of this importer instance (only retrieved once per run).
        """
        if self._marketable_cache is not None:
            return self._marketable_cache

        resp = self._get("v2/marketable", params)
        items: List[Any] = []
        if isinstance(resp, list):
            items = resp
        elif isinstance(resp, dict):
            for key in ("marketable", "items", "data", "ids"):
                if key in resp and isinstance(resp[key], list):
                    items = resp[key]
                    break

        s: Set[int] = set()
        for i in items:
            try:
                s.add(int(i))
            except Exception:
                continue

        self._marketable_cache = s
        return s

    def get_item_info(self, item_id: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        GET /v2/items/{itemId}
        """
        return self._get(f"v2/items/{item_id}", params)

    def get_server_id_by_name(self, name: str) -> int:
        """
        Helper: convert a server name (string) to its integer ID.
        Calls `get_servers()` and looks for a server dict with keys `name` and `id`.
        Matching is case-insensitive. Raises `ValueError` if not found.
        """
        resp = self.get_worlds()
        # Accept either a list or a dict containing a list under a common key
        worlds = []
        if isinstance(resp, list):
            worlds = resp
        elif isinstance(resp, dict):
            for key in ("worlds", "data", "items"):
                if key in resp and isinstance(resp[key], list):
                    worlds = resp[key]
                    break
            else:
                # Maybe the API returned a single world dict
                if "id" in resp and "name" in resp:
                    if str(resp.get("name","")).lower() == name.lower():
                        return int(resp.get("id"))
                    worlds = []

        for w in worlds:
            try:
                if str(w.get("name", "")).lower() == name.lower():
                    return int(w.get("id"))
            except Exception:
                continue

        raise ValueError(f"World name '{name}' not found")


# Example usage (remove or adapt for production):
if __name__ == "__main__":
    client = UniversalisImporter()
    try:
        # Replace with a real world name and item id when using.
        # Convert a world name to its numeric ID, then fetch the item.
        world_id = client.get_server_id_by_name("Siren")
        example = client.get_item(world_id, 6522)
        print(client.get_marketable_items())
        print("Item response keys:", list(example.keys()))
    except requests.HTTPError as e:
        print("HTTP error:", e)