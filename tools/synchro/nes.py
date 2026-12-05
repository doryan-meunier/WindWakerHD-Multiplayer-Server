"""Monstres nés en cours de route : communs eux aussi (2026-11-23).

Les monstres POSÉS dans une salle sont déjà communs : chaque jeu charge les mêmes, ils ont la même clé réseau
(``enemy_key`` : espèce, paramètres, position d'origine), et le jeu qui n'a pas l'autorité de la zone en fait des
marionnettes (``EnemyPuppets``). Un monstre NÉ PLUS TARD (sorti d'un générateur, invoqué par un Sorcier, lâché par un
Kargarok…) n'a pas cette chance : son origine est l'endroit où il est né, tiré au hasard ou propre à chaque jeu. Sa
clé n'existe donc que chez l'autorité, et les autres joueurs ne le voyaient pas du tout : il frappait un Link
« invisible », et l'on voyait son coéquipier se battre dans le vide.

Ce module, chez le joueur qui SUIT une autorité, donne un corps à ces monstres-là :

1. **Jumeler** : s'il y a chez nous un monstre de la même espèce et des mêmes paramètres qui, lui, n'existe pas chez
   l'autorité (notre générateur a sorti le sien de son côté), les deux n'en font plus qu'un : notre acteur prend la
   clé de celui de l'autorité. Aucune écriture dans le jeu. Le plus proche d'abord.
2. **Créer** : sinon, pour les espèces que le mod sait créer proprement (celles de l'invocation des Hanteurs, avec
   les mêmes paramètres assainis : jamais « porté », « générateur », « scripté »), le jeu crée le monstre là où il
   est chez l'autorité (``fopAcM_create``, commande 4), et l'acteur créé prend la clé.

Dans les deux cas la clé d'adoption (id de process -> clé de l'autorité) remplace la clé d'origine partout où le
client nomme ce monstre (``cle``) : il devient une marionnette comme les autres (position, pose, PV, mort rejouée,
coups rendus à l'autorité), et si l'autorité nous revient il continue sous la même clé.

Garde-fous : seulement en suivant une autorité distante, tout étant stable (mêmes délais que les orphelins) ; un
monstre doit manquer ``DELAI`` s de suite avant qu'on agisse (les acteurs d'une salle naissent sur plusieurs images) ;
une création qui ne paraît pas dans ``ATTENTE`` s est un échec, ``ECHECS_MAX`` échecs et la clé est abandonnée pour la
zone ; au plus ``MAX_ZONE`` créations par passage dans une zone ; jamais un boss ni un ennemi « local » (le filtre
est celui de l'appelant : ``permis``). Un monstre créé par nous que l'autorité n'a plus (parti sans mourir) est
supprimé ; un monstre jumelé retrouve simplement sa clé d'origine. Python pur, aucune lecture ni écriture ici.
"""
from __future__ import annotations

import math

DELAI = 1.5            # s : absent chez nous (ou absent chez l'autorité) avant d'agir
ATTENTE = 4.0          # s : une création doit être vue par le relevé avant…
ECHECS_MAX = 2         # créations ratées avant d'abandonner une clé (pour la zone)
MAX_ZONE = 12          # créations par passage dans une zone
JUMELAGE_MAX = 6000.0  # u : pas de jumelage entre deux monstres plus éloignés (deux bouts d'une grande salle)


def decoupe(key) -> tuple[int, int] | None:
    """(espèce, paramètres) d'une clé ``proc/PARAMS/x,y,z`` ; None si elle n'en est pas une."""
    if not isinstance(key, str):
        return None
    p = key.split("/")
    if len(p) != 3:
        return None
    try:
        proc, params = int(p[0]), int(p[1], 16)
        x, y, z = (int(v) for v in p[2].split(","))
    except ValueError:
        return None
    if not (0 <= proc <= 0xFFFF and 0 <= params <= 0xFFFFFFFF):
        return None
    return proc, params


def _vivant(e) -> bool:
    return not e.get("dead") and not (e.get("max_hp", 0) > 0 and e.get("hp", 1) <= 0)


def _pos(v):
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return None
    try:
        p = tuple(float(c) for c in v)
    except (TypeError, ValueError):
        return None
    return p if all(math.isfinite(c) and abs(c) < 1e7 for c in p) else None


class Nes:
    """``cle(pid, native)`` : la clé à utiliser pour un acteur. ``step`` rend les actions à faire par l'appelant :
    ("creer", clé, espèce, paramètres, position, angle) -> ``cree(clé, pid, now)`` ou ``rate(clé, now)`` ;
    ("supprimer", pid, clé)."""

    def __init__(self, enabled: bool = True, params_creation=None, permis=None):
        self.enabled = bool(enabled)
        # espèce, paramètres de l'autorité -> paramètres de création (None : on ne sait pas créer cette espèce)
        self.params_creation = params_creation or (lambda proc, params: None)
        self.permis = permis or (lambda proc: True)
        self.adoptes: dict[int, str] = {}          # id de process -> clé de l'autorité
        self.crees: set[int] = set()               # parmi eux, ceux que NOUS avons créés
        self.attente: dict[str, tuple[int, float]] = {}    # clé -> (id annoncé par la création, heure)
        self.manque: dict[str, float] = {}         # clé de l'autorité absente chez nous -> depuis
        self.perdu: dict[int, float] = {}          # adopté dont la clé n'est plus chez l'autorité -> depuis
        self.echecs: dict[str, int] = {}
        self.n_crees = self.n_jumeles = self.n_supprimes = self.n_rates = 0
        self.creations_zone = 0

    # --- identité ---------------------------------------------------------------------------------------
    def cle(self, pid: int, native: str) -> str:
        return self.adoptes.get(pid, native)

    def reset(self) -> None:
        """Changement de zone, chargement, déconnexion : les acteurs n'existent plus."""
        self.adoptes.clear()
        self.crees.clear()
        self.attente.clear()
        self.manque.clear()
        self.perdu.clear()
        self.echecs.clear()
        self.creations_zone = 0

    def cree(self, key: str, pid, now: float) -> None:
        """La création a été demandée au jeu (id annoncé, l'acteur naît dans les images qui suivent)."""
        if pid is None:
            self.rate(key, now)
            return
        self.attente[key] = (int(pid), now)
        self.adoptes[int(pid)] = key               # la clé est prête avant même que le relevé voie l'acteur
        self.crees.add(int(pid))
        self.creations_zone += 1
        self.n_crees += 1

    def rate(self, key: str, now: float) -> None:
        self.echecs[key] = self.echecs.get(key, 0) + 1
        self.n_rates += 1
        self.manque.pop(key, None)

    # --- le pas ---------------------------------------------------------------------------------------------
    def step(self, now: float, ok: bool, remote, locaux) -> list[tuple]:
        """``ok`` : on suit une autorité distante et tout est stable (sinon rien n'est décidé, les adoptions restent).
        ``remote`` : le relevé de l'autorité (dictionnaires ``key``, ``pos``, ``rotY``, ``hp``, ``max_hp``, ``dead``).
        ``locaux`` : nos monstres, dictionnaires ``key`` (déjà passée par ``cle``), ``pid``, ``proc``, ``params``,
        ``pos``."""
        if not self.enabled:
            return []
        locaux = [m for m in locaux or () if isinstance(m, dict) and isinstance(m.get("pid"), int)]
        pids = {m["pid"] for m in locaux}
        # créations en attente : vues, ou ratées
        for key, (pid, t) in list(self.attente.items()):
            if pid in pids:
                del self.attente[key]
            elif now - t > ATTENTE:
                del self.attente[key]
                self.adoptes.pop(pid, None)
                self.crees.discard(pid)
                self.rate(key, now)
        en_attente = {pid for pid, _t in self.attente.values()}
        # adoptés dont l'acteur n'existe plus (mort rejouée, salle quittée)
        for pid in [p for p in self.adoptes if p not in pids and p not in en_attente]:
            del self.adoptes[pid]
            self.crees.discard(pid)
            self.perdu.pop(pid, None)
        if not ok:
            self.manque.clear()
            self.perdu.clear()
            return []
        actions: list[tuple] = []
        entrees = {}
        for e in remote or ():
            if isinstance(e, dict) and isinstance(e.get("key"), str):
                entrees[e["key"]] = e
        # adoptés que l'autorité n'a plus : créé par nous -> supprimé ; jumelé -> rendu à sa clé d'origine
        for pid, key in list(self.adoptes.items()):
            if key in entrees or pid in en_attente:
                self.perdu.pop(pid, None)
                continue
            t0 = self.perdu.setdefault(pid, now)
            if now - t0 < DELAI:
                continue
            del self.perdu[pid]
            del self.adoptes[pid]
            if pid in self.crees:
                self.crees.discard(pid)
                self.n_supprimes += 1
                actions.append(("supprimer", pid, key))
        chez_nous = {m["key"] for m in locaux} | set(self.attente)
        # nos monstres que l'autorité n'a pas (candidats au jumelage) : jamais un adopté
        libres = [m for m in locaux if m["key"] not in entrees and m["pid"] not in self.adoptes
                  and _pos(m.get("pos")) is not None]
        for key in [k for k in self.manque if k not in entrees or k in chez_nous]:
            del self.manque[key]
        for key, e in entrees.items():
            if key in chez_nous or not _vivant(e):
                continue
            pp = decoupe(key)
            pos = _pos(e.get("pos"))
            if pp is None or pos is None or not self.permis(pp[0]) or self.echecs.get(key, 0) >= ECHECS_MAX:
                continue
            t0 = self.manque.setdefault(key, now)
            if now - t0 < DELAI:
                continue
            proc, params = pp
            memes = [m for m in libres if m.get("proc") == proc and (m.get("params", -1) & 0xFFFFFFFF) == params]
            if memes:
                m = min(memes, key=lambda m: math.dist(_pos(m["pos"]), pos))
                if math.dist(_pos(m["pos"]), pos) <= JUMELAGE_MAX:
                    libres.remove(m)
                    self.adoptes[m["pid"]] = key
                    self.n_jumeles += 1
                    del self.manque[key]
                    actions.append(("jumeler", m["pid"], key))
                    continue
            pc = self.params_creation(proc, params)
            if pc is None or self.creations_zone + sum(1 for a in actions if a[0] == "creer") >= MAX_ZONE:
                continue
            del self.manque[key]
            try:
                rot = int(e.get("rotY", 0))
            except (TypeError, ValueError):
                rot = 0
            actions.append(("creer", key, proc, pc & 0xFFFFFFFF, pos, rot))
        return actions

    def status(self) -> str:
        if not self.enabled:
            return "désactivé"
        return (f"{len(self.adoptes)} suivi(s) ; {self.n_crees} créé(s), {self.n_jumeles} jumelé(s), "
                f"{self.n_supprimes} retiré(s), {self.n_rates} raté(s)")
