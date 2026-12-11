"""Replace ricarica_stazioni and ricarica_connettori with the EV charging
points of the PUN (Piattaforma Unica Nazionale, GSE; CC BY 4.0).

The PUN has no open data download anymore: its portal API needs requests
signed (SigV4) with guest AWS Cognito credentials, whose pool id is public
in https://www.piattaformaunicanazionale.it/config.json. Flow (the same as
AgID's Cruscotto Italia ETL):
  1. POST v1/chargepoints/public/map/search, paged: every evse_id
  2. POST v1/chargepoints/group, 100 evse_id per call: full records
Both tables are emptied and reloaded in ONE transaction, so the API never
sees them empty or half loaded; any error keeps the previous data.

Usage: python -m jobs.import_pun
"""
import datetime
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from collections import Counter

from jobs.db import connect
from jobs.migrate import migrate

REGION = "eu-south-1"
IDENTITY_POOL_ID = "eu-south-1:e3b2ab05-2046-43dd-8ed0-c0f14c69d507"
COGNITO_URL = f"https://cognito-identity.{REGION}.amazonaws.com/"
API_HOST = "api.pun.piattaformaunicanazionale.it"
PAGE_SIZE = 1000          # map/search page
GROUP_SIZE = 100          # evse_id per group call (the portal's own limit)
CREDENTIALS_MAX_AGE = 45 * 60   # guest credentials last 1 hour
ATTEMPTS = 4
TIMEOUT = 60
USER_AGENT = "mypb-import-pun/1.0"
# Italy, generously: drops points with swapped or zero coordinates
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = 35.0, 47.5, 6.0, 19.0
# refuse an import that loses more than half of the stations: more likely a
# PUN problem than half of Italy's charging points gone overnight
MIN_SHARE_OF_PREVIOUS = 0.5


class HTTPStatusError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]!r}")
        self.status = status


def _post(url, body, headers):
    req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT, **headers},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise HTTPStatusError(e.code, e.read()) from None


def _cognito(target, payload):
    return _post(COGNITO_URL, json.dumps(payload).encode(),
                 {"Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": target})


def guest_credentials():
    identity = _cognito("AWSCognitoIdentityService.GetId",
                        {"IdentityPoolId": IDENTITY_POOL_ID})["IdentityId"]
    return _cognito("AWSCognitoIdentityService.GetCredentialsForIdentity",
                    {"IdentityId": identity})["Credentials"]


def sigv4_headers(credentials, host, path, body, now):
    """Headers of a SigV4-signed POST (service execute-api, no query string)."""
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    headers = {
        "content-type": "application/json",
        "host": host,
        "x-amz-date": amz_date,
        "x-amz-security-token": credentials["SessionToken"],
    }
    signed = ";".join(sorted(headers))
    canonical = "\n".join([
        "POST", path, "",
        *(f"{k}:{headers[k]}" for k in sorted(headers)), "",
        signed, hashlib.sha256(body).hexdigest(),
    ])
    scope = f"{day}/{REGION}/execute-api/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + credentials["SecretKey"]).encode()
    for part in (day, REGION, "execute-api", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={credentials['AccessKeyId']}/{scope}, "
        f"SignedHeaders={signed}, Signature={signature}"
    )
    return headers


class PunClient:
    def __init__(self):
        self._credentials, self._since = None, 0.0

    def _fresh_credentials(self, force=False):
        if force or self._credentials is None or time.monotonic() - self._since > CREDENTIALS_MAX_AGE:
            self._credentials, self._since = guest_credentials(), time.monotonic()
        return self._credentials

    def post(self, path, payload):
        """Signed POST with retries; new credentials after a 401/403."""
        body = json.dumps(payload).encode()
        force = False
        for attempt in range(1, ATTEMPTS + 1):
            credentials = self._fresh_credentials(force)
            now = datetime.datetime.now(datetime.timezone.utc)
            try:
                return _post(f"https://{API_HOST}{path}", body,
                             sigv4_headers(credentials, API_HOST, path, body, now))
            except HTTPStatusError as e:
                if attempt == ATTEMPTS or not (e.status in (401, 403, 429) or e.status >= 500):
                    raise
                force = e.status in (401, 403)
            except (urllib.error.URLError, TimeoutError):
                if attempt == ATTEMPTS:
                    raise
            time.sleep(2 ** attempt)

    def evse_ids(self):
        ids, page = [], 0
        while True:
            d = self.post("/v1/chargepoints/public/map/search", {"page": page, "size": PAGE_SIZE})
            content = d.get("content") or []
            ids.extend(c["evse_id"] for c in content if c.get("evse_id"))
            if d.get("last", True) or not content:
                return list(dict.fromkeys(ids))  # unique, in order
            page += 1

    def records(self, ids):
        out = []
        for i in range(0, len(ids), GROUP_SIZE):
            out.extend(self.post("/v1/chargepoints/group", ids[i:i + GROUP_SIZE]) or [])
        return out


def _text(v):
    v = v.strip() if isinstance(v, str) else None
    return v or None


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _kw(watts):
    """max_electric_power (W) -> kW with one decimal; None when missing or absurd."""
    w = _float(watts)
    if w is None:
        return None
    kw = round(w / 1000, 1)
    return kw if 0 < kw <= 2000 else None


def parse_records(records):
    """(stazioni, connettori, skipped) from /chargepoints/group records.

    stazioni: (id_location, operatore, indirizzo, comune, provincia, lat, lon)
    connettori: (id_location, id_evse, presa, corrente, potenza_kw)
    Keeps every EVSE the PUN public map lists, also those still waiting for
    GSE validation (publicationStatus WAITING_VALIDATION_DATA, about a third);
    skips duplicates and those without a location or outside Italy.
    """
    stazioni, operatori, connettori = {}, {}, []
    seen, skipped = set(), 0
    for rec in records:
        loc = rec.get("location") or {}
        evse = rec.get("evse_id")
        id_location = rec.get("locationId") or loc.get("_id")
        coords = loc.get("coordinates") or rec.get("coordinates") or {}
        lat, lon = _float(coords.get("latitude")), _float(coords.get("longitude"))
        if (not evse or not id_location or evse in seen
                or lat is None or lon is None
                or not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX)):
            skipped += 1
            continue
        seen.add(evse)
        stazioni.setdefault(id_location, (
            id_location, _text(loc.get("address")), _text(loc.get("city")),
            _text(loc.get("state")), lat, lon,
        ))
        operatore = _text(rec.get("businessName"))
        if operatore:
            operatori.setdefault(id_location, Counter())[operatore] += 1
        for c in rec.get("connectors") or []:
            power_type = (c.get("power_type") or "").upper()
            corrente = "DC" if power_type == "DC" else "AC" if power_type.startswith("AC") else None
            if corrente:
                connettori.append((id_location, evse, _text(c.get("standard")), corrente,
                                   _kw(c.get("max_electric_power"))))
    # the operator of most of its EVSE
    rows = [
        (s[0], operatori[s[0]].most_common(1)[0][0] if s[0] in operatori else None, *s[1:])
        for s in stazioni.values()
    ]
    return rows, connettori, skipped


def import_pun(conn, client=None):
    client = client or PunClient()
    ids = client.evse_ids()
    print(f"import_pun: {len(ids)} evse_id")
    stazioni, connettori, skipped = parse_records(client.records(ids))
    previous = conn.execute("SELECT count(*) FROM ricarica_stazioni").fetchone()[0]
    if not stazioni or len(stazioni) < previous * MIN_SHARE_OF_PREVIOUS:
        raise RuntimeError(
            f"import_pun: {len(stazioni)} stations against {previous} now, keeping current data"
        )

    with conn.transaction():
        conn.execute("TRUNCATE ricarica_stazioni, ricarica_connettori")
        with conn.cursor() as cur:
            with cur.copy(
                "COPY ricarica_stazioni (id_location, operatore, indirizzo, comune, provincia, "
                "latitudine, longitudine) FROM STDIN"
            ) as copy:
                for rec in stazioni:
                    copy.write_row(rec)
            with cur.copy(
                "COPY ricarica_connettori (id_location, id_evse, presa, corrente, potenza_kw) "
                "FROM STDIN"
            ) as copy:
                for rec in connettori:
                    copy.write_row(rec)
        conn.execute(
            "INSERT INTO import_info (nome, banner, data_estrazione, righe, imported_at) "
            "VALUES ('pun', NULL, NULL, %s, now()) "
            "ON CONFLICT (nome) DO UPDATE SET righe = EXCLUDED.righe, "
            "imported_at = EXCLUDED.imported_at",
            (len(stazioni),),
        )
    print(f"import_pun: {len(stazioni)} stazioni, {len(connettori)} connettori "
          f"({skipped} evse skipped)")


def main():
    with connect() as conn:
        migrate(conn)
        import_pun(conn)


if __name__ == "__main__":
    main()
