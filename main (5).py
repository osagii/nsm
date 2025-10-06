import json, random, requests, time, os, re, sys
from dotenv import load_dotenv

# ===============================
# Load .env
# ===============================
load_dotenv()

# ===============================
# Bagian Konfigurasi Wurk
# ===============================
API_BASE = "https://wurk.fun"
LIST_URL = f"{API_BASE}/api/jobs/open"
JOB_URL_TMPL = f"{API_BASE}/api/jobs/{{sid}}"
VERIFY_URL_TMPL = f"{API_BASE}/api/jobs/{{sid}}/verify-retweets"
PARAMS = {"sort": "reward_desc", "limit": "100", "offset": "0"}

with open("wurk.json", "r", encoding="utf-8") as f:
    ACCOUNTS = json.load(f)["accounts"]
ACCOUNT_LIST = list(ACCOUNTS.items())

# ===============================
# Bagian Konfigurasi Twitter
# ===============================
CREATE_QID = "ojPdsZsimiJrUGLR1sjUtA"
DELETE_QID = "iQtK4dl5hBmXewYZuEOKVw"

def load_accounts_twitter():
    accs = {}
    for key, value in os.environ.items():
        if key.startswith("HEADERS_"):
            try:
                headers = json.loads(value)
                accs[key.lower()] = headers
            except Exception as e:
                print(f"[error] gagal load {key}: {e}")
    return accs

TW_ACCOUNTS = load_accounts_twitter()

# ===============================
# Fungsi Wurk
# ===============================
def base_headers():
    return {
        "accept": "*/*",
        "accept-language": "id,en;q=0.9",
        "cache-control": "no-cache",
        "pragma": "no-cache",
        "priority": "u=1, i",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
        "origin": API_BASE,
    }

def list_jobs(cookies):
    r = requests.get(LIST_URL, params=PARAMS, cookies=cookies, headers=base_headers(), timeout=30)
    r.raise_for_status()
    js = r.json()
    jobs = js.get("jobs", []) or []
    out = []
    for j in jobs:
        pid = j.get("pid") or (j.get("tweet_snapshot") or {}).get("id")
        sid = j.get("short_id")
        if pid and sid:
            out.append((pid, sid))
    return out

def job_completed(sid, cookies):
    r = requests.get(JOB_URL_TMPL.format(sid=sid), headers=base_headers(), cookies=cookies, timeout=20)
    if r.status_code != 200:
        return False
    js = r.json()
    st = ((js.get("userState") or {}).get("status") or "").lower()
    return st == "completed"

def verify_once(sid, cookies):
    h = dict(base_headers())
    h["x-csrf-token"] = cookies.get("XSRF-TOKEN", "")
    r = requests.post(VERIFY_URL_TMPL.format(sid=sid), headers=h, cookies=cookies, timeout=30)
    if r.status_code == 200:
        return "OK", None
    if r.status_code == 429:
        try:
            msg = (r.json().get("message") or "").lower()
        except:
            msg = (r.text or "").lower()
        if "verification is in progress" in msg or "try again" in msg:
            return "INPROG", 10
        m = re.search(r"(\d+)\s*seconds?", msg)
        if m:
            return "WAIT", int(m.group(1))
        return "WAIT", 10
    return "WAIT", 10

def verify_poll(sid, name, cookies):
    start = time.time()
    while True:
        if job_completed(sid, cookies):
            mark_done(name, sid)
            print(f"[{name}] {sid}=DONE status=completed")
            return True
        status, wait = verify_once(sid, cookies)
        if status == "OK":
            mark_done(name, sid)
            print(f"[{name}] {sid}=DONE verify=200")
            return True
        if time.time() - start > 30:
            if job_completed(sid, cookies):
                mark_done(name, sid)
                print(f"[{name}] {sid}=DONE status=completed-late")
                return True
            mark_skip(name, sid)
            print(f"[{name}] {sid}=SKIP after 5m")
            return False
        sleep_for = 10 if wait is None else wait
        print(f"[{name}] {sid}=POLL {sleep_for}s")
        time.sleep(sleep_for)

def mark_done(name, sid):
    path = f"{name}.txt"
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{sid}\n")
    except:
        pass

def mark_skip(name, sid):
    path = f"skip_{name}.txt"
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{sid}\n")
    except:
        pass

def already_done(name, sid):
    path = f"{name}.txt"
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            return sid in {x.strip() for x in f if x.strip()}
    except:
        return False

def already_skip(name, sid):
    path = f"skip_{name}.txt"
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            return sid in {x.strip() for x in f if x.strip()}
    except:
        return False

# ===============================
# Fungsi Twitter
# ===============================
def post_json(url, headers, payload):
    while True:
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=30)
            break
        except:
            continue
    if r.status_code == 401:
        return "EXPIRED 401"
    try:
        return r.json()
    except:
        return r.text

def try_create_once(headers, tweet_id):
    payload = {"variables":{"tweet_id":str(tweet_id),"dark_request":False},"queryId":CREATE_QID}
    url = f"https://x.com/i/api/graphql/{CREATE_QID}/CreateRetweet"
    res = post_json(url, headers, payload)
    if isinstance(res, str):
        return "EXPIRED 401" if res == "EXPIRED 401" else "RETRY"
    if "errors" in res and res["errors"]:
        err = res["errors"][0]
        name = err.get("name") or err.get("extensions", {}).get("name") or ""
        code = str(err.get("code") or err.get("extensions", {}).get("code") or "")
        msg  = (err.get("message") or "").lower()
        if code == "465" or "outdated" in msg:
            return "SKIP 465"
        if code == "144" or "no status found" in msg:
            return "SKIP 144"
        if code == "327" or "already retweeted" in msg:
            return "OK already"
        if "authorization" in name and code == "187":
            return "OK already"
        if "authorization" in name:
            return "RETRY"
    data = res.get("data", {}).get("create_retweet", {}).get("retweet_results", {})
    result = data.get("result") if isinstance(data, dict) else None
    if result:
        rid = result.get("rest_id")
        return f"OK rest_id={rid}" if rid else "OK"
    return "RETRY"

def ensure_create(headers, tid, max_backoff=12, max_total=90):
    backoff = 2
    start = time.time()
    while True:
        out = try_create_once(headers, tid)
        if out.startswith("OK") or out == "OK already" or out == "EXPIRED 401" or out.startswith("SKIP"):
            print(out, flush=True)
            return out
        if time.time() - start > max_total:
            print("TIMEOUT", flush=True)
            return "TIMEOUT"
        print(f"retry in {backoff}s", flush=True)
        time.sleep(backoff)
        backoff = min(max_backoff, backoff * 2)

def run_rt(pid):
    for name, headers in TW_ACCOUNTS.items():
        result = ensure_create(headers, pid)
        if result.startswith("OK"):
            return "OK"
        if result.startswith("SKIP"):
            mark_skip(name, pid)
            return "SKIP"
    return "OTHER"

# ===============================
# Main Loop
# ===============================
def main():
    seen = set()
    while True:
        fetch_name, fetch_cookies = random.choice(ACCOUNT_LIST)
        try:
            jobs = list_jobs(fetch_cookies)
        except Exception as e:
            print(f"[fetch] error {e}")
            time.sleep(15)
            continue
        for pid, sid in jobs:
            if (pid, sid) in seen:
                continue
            seen.add((pid, sid))
            print(f"job new sid={sid} pid={pid}")
            rt = run_rt(pid)
            if rt == "OK":
                pass
            elif rt == "SKIP":
                pass
            else:
                pass
            for name, cookies in ACCOUNT_LIST:
                if already_done(name, sid) or already_skip(name, sid):
                    continue
                if job_completed(sid, cookies):
                    mark_done(name, sid)
                    print(f"[{name}] {sid}=DONE status=completed")
                    continue
                verify_poll(sid, name, cookies)
        time.sleep(30)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
