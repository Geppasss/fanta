#!/usr/bin/env python3
"""Scarica i dati della Serie A da football-data.org e da API-Football e li salva in data/seriea.json.

Chiavi (variabili d'ambiente, dai Secrets di GitHub):
  FOOTBALL_DATA_TOKEN  token gratuito di football-data.org  (calendario, classifica, risultati)
  APIFOOTBALL_KEY      chiave gratuita di API-Football      (statistiche dei giocatori, infortuni)
Se una delle due manca o non funziona, lo script va avanti con l'altra e scrive il motivo in "status".
"""
import datetime as dt
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

UA = "fanta-consigli/1.0"
FD_BASE = os.environ.get("FD_BASE", "https://api.football-data.org/v4")
AF_BASE = os.environ.get("AF_BASE", "https://v3.football.api-sports.io")
FD_TOKEN = os.environ.get("FOOTBALL_DATA_TOKEN", "").strip()
AF_KEY = os.environ.get("APIFOOTBALL_KEY", "").strip()
OUT = os.environ.get("OUT", "data/seriea.json")
LEAGUE = int(os.environ.get("AF_LEAGUE", "135"))
PAUSE = float(os.environ.get("AF_PAUSE", "7"))      # il piano gratuito ammette poche richieste al minuto
TODAY = dt.date.today()
SEASON = int(os.environ.get("AF_SEASON") or (TODAY.year if TODAY.month >= 7 else TODAY.year - 1))
POS = {"Goalkeeper": "P", "Defender": "D", "Midfielder": "C", "Attacker": "A"}


def log(*a):
    print(*a, flush=True)


def http_get(url, headers, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=dict(headers, **{"User-Agent": UA}))
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:300]
            last = RuntimeError("HTTP %s: %s" % (e.code, body))
            if e.code == 429 and i < tries - 1:
                log("  troppe richieste, aspetto un minuto")
                time.sleep(65)
                continue
            raise last
        except Exception as e:  # rete o JSON
            last = e
            if i < tries - 1:
                time.sleep(5)
    raise last


def fd(path):
    return http_get(FD_BASE + path, {"X-Auth-Token": FD_TOKEN})


def af(path, params):
    url = AF_BASE + path + "?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        j = http_get(url, {"x-apisports-key": AF_KEY})
        err = j.get("errors")
        if err:
            msg = "; ".join(map(str, err)) if isinstance(err, list) else json.dumps(err, ensure_ascii=False)
            if isinstance(err, dict) and "rateLimit" in err and attempt < 3:
                log("  limite al minuto raggiunto, aspetto")
                time.sleep(65)
                continue
            raise RuntimeError(msg)
        time.sleep(PAUSE)
        return j
    raise RuntimeError("troppi tentativi")


def strip(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "")) if unicodedata.category(c) != "Mn")


STOP = {"fc", "ac", "as", "ss", "ssc", "us", "afc", "calcio", "acf", "bc", "cfc", "1913", "1907", "1909", "1928", "1919"}


def tkey(s):
    words = re.findall(r"[a-z0-9]+", strip(s).lower())
    return "".join(w for w in words if w not in STOP)


def same_team(a_names, b_names):
    best = 0
    for a in a_names:
        for b in b_names:
            ka, kb = tkey(a), tkey(b)
            if not ka or not kb:
                continue
            if ka == kb:
                best = max(best, 3)
            elif min(len(ka), len(kb)) >= 4 and (ka in kb or kb in ka):
                best = max(best, 2)
            elif ka[:5] == kb[:5] and len(ka) >= 5:
                best = max(best, 1)
    return best


# ----------------------------------------------------------------- football-data.org
def load_fd(res):
    st = {"ok": False, "msg": ""}
    res["status"]["football-data"] = st
    if not FD_TOKEN:
        st["msg"] = "token mancante (Secret FOOTBALL_DATA_TOKEN)"
        return
    try:
        matches = fd("/competitions/SA/matches")["matches"]
        table = fd("/competitions/SA/standings")["standings"]
        table = next(t for t in table if t.get("type") == "TOTAL")["table"]
    except Exception as e:
        st["msg"] = str(e)[:300]
        return
    open_st = ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED")
    todo = [m for m in matches if m.get("status") in open_st]
    done = [m for m in matches if m.get("status") == "FINISHED"]
    if todo:
        md = min(m["matchday"] for m in todo)
        res["matchday"] = md
        res["fixtures"] = sorted(
            [{"d": m["utcDate"], "h": m["homeTeam"].get("shortName") or m["homeTeam"]["name"],
              "a": m["awayTeam"].get("shortName") or m["awayTeam"]["name"]} for m in todo if m["matchday"] == md],
            key=lambda x: x["d"])
    teams = {}
    for row in table:
        t = row["team"]
        n = max(row.get("playedGames") or 0, 1)
        teams[t["id"]] = {"name": t["name"], "short": t.get("shortName") or t["name"], "pos": row["position"],
                          "played": row.get("playedGames") or 0, "pts": row.get("points") or 0,
                          "gf": row.get("goalsFor") or 0, "ga": row.get("goalsAgainst") or 0,
                          "gfpg": round((row.get("goalsFor") or 0) / n, 2), "gapg": round((row.get("goalsAgainst") or 0) / n, 2),
                          "form": "", "next": None}
    done.sort(key=lambda m: m["utcDate"])
    for m in done:
        sc = m["score"]["fullTime"]
        if sc.get("home") is None:
            continue
        h, a = m["homeTeam"]["id"], m["awayTeam"]["id"]
        for tid, gf, ga in ((h, sc["home"], sc["away"]), (a, sc["away"], sc["home"])):
            if tid in teams:
                teams[tid]["form"] += "V" if gf > ga else ("P" if gf < ga else "N")
    for t in teams.values():
        t["form"] = t["form"][-5:]
    for m in sorted(todo, key=lambda x: x["utcDate"]):
        h, a = m["homeTeam"]["id"], m["awayTeam"]["id"]
        if h in teams and teams[h]["next"] is None:
            teams[h]["next"] = {"opp": teams[a]["short"] if a in teams else m["awayTeam"]["name"], "home": True, "d": m["utcDate"]}
        if a in teams and teams[a]["next"] is None:
            teams[a]["next"] = {"opp": teams[h]["short"] if h in teams else m["homeTeam"]["name"], "home": False, "d": m["utcDate"]}
    res["teams"] = list(teams.values())
    st["ok"] = True
    st["msg"] = "%d squadre, %d partite da giocare" % (len(teams), len(todo))


# ----------------------------------------------------------------- API-Football
def load_af(res):
    st = {"ok": False, "msg": ""}
    res["status"]["api-football"] = st
    if not AF_KEY:
        st["msg"] = "chiave mancante (Secret APIFOOTBALL_KEY)"
        return
    players = {}
    try:
        page, total = 1, 1
        while page <= total:
            j = af("/players", {"league": LEAGUE, "season": SEASON, "page": page})
            total = int((j.get("paging") or {}).get("total") or 1)
            for it in j.get("response", []):
                p = it["player"]
                stats = [s for s in it.get("statistics", []) if (s.get("league") or {}).get("id") in (LEAGUE, None)] or it.get("statistics", [])
                if not stats:
                    continue
                s = max(stats, key=lambda x: ((x.get("games") or {}).get("minutes") or 0))
                g, gl, cd = s.get("games") or {}, s.get("goals") or {}, s.get("cards") or {}
                pos = POS.get(g.get("position"))
                if not pos:
                    continue
                try:
                    rating = round(float(g.get("rating")), 2) if g.get("rating") else None
                except (TypeError, ValueError):
                    rating = None
                players[p["id"]] = {
                    "id": p["id"], "n": p.get("name") or "", "f": p.get("firstname") or "", "l": p.get("lastname") or "",
                    "t": (s.get("team") or {}).get("name") or "", "r": pos,
                    "ap": g.get("appearences") or 0, "st": g.get("lineups") or 0, "mi": g.get("minutes") or 0, "vt": rating,
                    "g": gl.get("total") or 0, "as": gl.get("assists") or 0, "gc": gl.get("conceded") or 0, "sv": gl.get("saves") or 0,
                    "y": cd.get("yellow") or 0, "rd": (cd.get("red") or 0) + (cd.get("yellowred") or 0)}
            log("  giocatori, pagina %d di %d" % (page, total))
            page += 1
    except Exception as e:
        st["msg"] = "giocatori: " + str(e)[:300]
        if not players:
            return
    res["players"] = list(players.values())
    # infortuni e squalifiche per le date della prossima giornata
    dates = sorted({f["d"][:10] for f in res.get("fixtures", [])})
    inj = {}
    try:
        if not dates:
            j = af("/fixtures", {"league": LEAGUE, "season": SEASON, "next": 10})
            dates = sorted({x["fixture"]["date"][:10] for x in j.get("response", [])})
        for d in dates[:5]:
            j = af("/injuries", {"league": LEAGUE, "season": SEASON, "date": d})
            for it in j.get("response", []):
                pl = it["player"]
                kind = "out" if "missing" in str(pl.get("type", "")).lower() else "dubbio"
                old = inj.get(pl["id"])
                if old is None or kind == "out":
                    inj[pl["id"]] = {"t": kind, "r": pl.get("reason") or ""}
        res["injuries"] = inj
        res["injuries_ok"] = True
    except Exception as e:
        st["msg"] = (st["msg"] + " | " if st["msg"] else "") + "infortuni: " + str(e)[:300]
    st["ok"] = bool(players)
    if not st["msg"]:
        st["msg"] = "%d giocatori, %d infortuni/squalifiche" % (len(players), len(inj))


def link_teams(res):
    af_names = sorted({p["t"] for p in res.get("players", []) if p["t"]})
    for t in res.get("teams", []):
        best, name = 0, None
        for n in af_names:
            sc = same_team([t["name"], t["short"]], [n])
            if sc > best:
                best, name = sc, n
        t["af"] = name


def main():
    res = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "season": SEASON,
           "matchday": None, "fixtures": [], "teams": [], "players": [], "injuries": {}, "injuries_ok": False, "status": {}}
    old = {}
    try:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        pass
    log("football-data.org...")
    load_fd(res)
    log("API-Football...")
    load_af(res)
    link_teams(res)
    # se una fonte fallisce oggi, tengo i dati buoni dell'ultima volta
    if not res["players"] and old.get("players"):
        res["players"], res["injuries"], res["injuries_ok"] = old["players"], old.get("injuries", {}), old.get("injuries_ok", False)
        res["status"]["api-football"]["msg"] += " (uso i dati dell'ultimo aggiornamento riuscito: %s)" % old.get("updated", "?")
        link_teams(res)
    if not res["teams"] and old.get("teams"):
        res["teams"], res["fixtures"], res["matchday"] = old["teams"], old.get("fixtures", []), old.get("matchday")
        res["status"]["football-data"]["msg"] += " (uso il calendario dell'ultimo aggiornamento riuscito)"
        link_teams(res)
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    log("\n=== RIEPILOGO ===")
    for k, v in res["status"].items():
        log("%-14s %s  %s" % (k, "OK  " if v["ok"] else "ERRORE", v["msg"]))
    log("stagione %s, giornata %s, %d giocatori, %d squadre" % (SEASON, res["matchday"], len(res["players"]), len(res["teams"])))
    if not any(v["ok"] for v in res["status"].values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
