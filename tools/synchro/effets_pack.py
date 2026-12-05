"""Effets propres aux Hanteurs par le graphic pack (CALL 11, bit 11 des capacités ; --effets-pack).

Avant (et toujours sans l'option ou sans le bit) : l'invocation, la possession, la relâche, la potion, la libération et
l'échange « comme dans Crawl » sont montrés par la fumée de mort d'un monstre (daDisappear, synchro/hanteurs.py
EFFETS_FUMEE). Un Link peut croire que le monstre vient de mourir.

Avec le pack v19 à jour (bit 11) ET l'option ``--effets-pack`` du client : le pack joue une RECETTE constante, la même
table que ci-dessous, recopiée dans l'asm (``wwmp_effet_recettes``) : jusqu'à deux effets de particules du jeu
(``dPa_control_c::set`` ou ``setStripes``) et un son (``mDoAud_seStart``), à la position écrite en +0x40 de la boîte. Le
PC n'envoie que le NUMÉRO de recette : jamais un numéro d'effet, de son, ni un pointeur.

Choix des effets (relevés dans le cking.rpx sur les 1255 appels de ``set`` et les 1374 de ``mDoAud_seStart``) :

- 0x3EB / 0x3EC + son 0x692F : apparition d'un coffre (daTbox_c::demoInitAppear 0x024B67E4, seul site).
- 0x15 par setStripes : volutes d'esprit seules de daDisappear (0x0212480C), sans fumée ni éclair.
- 0x1F1 / 0x1F4 : lumières d'ouverture de coffre (daTbox 0x024B6494).
- Sons 0x5932, 0x5933, 0x107F : possession du Poe (0x0244FBD4, 0x0244FFF8, 0x0244FF14). Banque d'ennemi : sans
  doute MUETS hors des stages où un Poe est chargé [HYPO, non vu en jeu] ; ``--effets-pack-muet`` coupe tous les sons.

Refusés (INTERDITS, vérifié par les tests) : les étincelles de coup (0x0C, 0x0D, 0x0F, 0x10, 0x27B : un Link croirait le
monstre frappé), les effets de mort de daDisappear (0x13, 0x14, 0x16 : c'est ce qu'on veut éviter), 0x1F5 (gardé et
piloté par le coffre, peut-être sans fin) et tout effet >= 0x4000 (rappel par défaut, ou banque de la scène).

Une exception, la recette 7 (lot L4 de la latence, docs/etudes/rollback_netcode.md A4 ; bit 25 des capacités) : le
RETOUR LOCAL d'un coup d'épée porté sur une marionnette, chez l'attaquant. Là, faire croire que le monstre est frappé est
le but (il l'est, chez l'autorité). Étincelle 0x0D : celle du Bokoblin frappé sans mourir (0x020AAA48 ``li r5, 0xd`` /
0x020AAA50 ``bl dPa_control_c::set``, branche « PV > 0 » ; 0x10 et 0x0F sont celles du coup fatal) ; son 0x2803 : celui
que cc_at_check (0x025192A8) fait jouer pour un coup d'épée (0x02518BE8 rend 0x2803 pour mSe 1, appel 0x02519730).
Recettes de coup : ``RECETTES_COUP`` (seules à pouvoir porter une étincelle de ``INTERDITS``, et seulement elle).

Tous les sites d'origine jettent le pointeur rendu par le jeu : ce sont des effets finis. Leur durée exacte et leur
aspect n'ont PAS été vus en jeu (docs/dev/tests/PLAN_TEST_SYNCHRO.md, EP1 à EP8).
"""
from __future__ import annotations

import struct

# n° de recette -> (effet 1, effet 2, son, drapeaux) ; 0 = rien ; drapeau STRIPES : effet 2 par setStripes
STRIPES = 0x01
RECETTES = (
    (0x03EB, 0x03EC, 0x692F, 0),          # 0 invocation
    (0x0000, 0x0015, 0x5932, STRIPES),    # 1 possession d'un monstre
    (0x0000, 0x0015, 0x5933, STRIPES),    # 2 relâche
    (0x01F4, 0x0015, 0x107F, STRIPES),    # 3 potion sur un Link
    (0x01F1, 0x01F4, 0x692F, 0),          # 4 libération
    (0x03EB, 0x0015, 0x5933, STRIPES),    # 5 échange Crawl (chute)
    (0x03EB, 0x03EC, 0x0000, 0),          # 6 apparition du nouveau Link
    (0x000D, 0x0000, 0x2803, 0),          # 7 coup porté (retour local chez l'attaquant ; bit 25)
)
N_RECETTES = len(RECETTES)
# ce qui arrive (synchro/hanteurs.py EFFETS_FUMEE) -> recette
RECETTE = {"invoque": 0, "possede": 1, "lache": 2, "potion": 3, "libere": 4, "echange": 5, "apparition": 6}
RECETTE_COUP = 7                          # retour local d'un coup (synchro/coups_monstres.py), pack avec le bit 25
RECETTES_COUP = frozenset({RECETTE_COUP})
ETINCELLE_COUP, SON_COUP = 0x000D, 0x2803 # seules permises dans une recette de coup
# jamais dans une recette (voir l'en-tête)
INTERDITS = frozenset({0x0C, 0x0D, 0x0F, 0x10, 0x27B, 0x13, 0x14, 0x16, 0x1F5})
EFFET_MAX = 0x4000                        # effets < 0x4000 seulement (banque commune, sans rappel par défaut)
SONS = frozenset({0x692F, 0x5932, 0x5933, 0x107F})
COORD_MAX = float(1 << 20)                # le pack refuse |c| >= 2^20 (-4)
SANS_SON = 0x1                            # arg2 de CALL 11


def table_pack(recettes=RECETTES) -> bytes:
    """Octets de ``wwmp_effet_recettes`` : 8 octets par recette {u16, u16, u16, u8 drapeaux, u8 0}."""
    out = bytearray()
    for i, (fx1, fx2, son, dr) in enumerate(recettes):
        coup = i in RECETTES_COUP
        for fx in (fx1, fx2):
            if coup and fx and fx != ETINCELLE_COUP:
                raise ValueError(f"recette de coup : effet 0x{fx:X} refusé")
            if fx and ((fx in INTERDITS and not coup) or not 0 < fx < EFFET_MAX):
                raise ValueError(f"effet 0x{fx:X} refusé")
        if son and son not in (SONS | {SON_COUP} if coup else SONS):
            raise ValueError(f"son 0x{son:X} hors liste")
        if dr & ~STRIPES or (dr & STRIPES and not fx2):
            raise ValueError("drapeaux invalides")
        out += struct.pack(">HHHBB", fx1, fx2, son, dr, 0)
    return bytes(out)


# --- recettes du MOD NATIF seul (2026-12-05, mod 0.66.0 : sons choisis par le joueur) ---------------------------------
# Les recettes 0 à 7 restent celles du pack (essais jumeaux pack / natif). Le mod natif en a d'autres, à la suite, dans
# natif/mod_wwmp/effets.c (table ``natives``, comparée à celle-ci par tests/test_effets_pack.py). Drapeau SANS_POS : le
# son est joué SANS position (mDoAud_seStart(son, NULL, 0, 0)), comme le jeu joue ses sons de système. Chaque son est
# prouvé par un site du cking.rpx (tests/test_effets_pack.py TestRpxSonsNatifs) ; AUCUN n'a été écouté en jeu, et les
# sons d'ennemi ou d'objet (0x59xx, 0x69xx) peuvent être muets hors des lieux où leur banque est chargée [HYPO] :
#   0x69E0 : invocation du Sorcier (0x024E94C8 ``li r3`` / 0x024E94D0 ``bl mDoAud_seStart``) ;
#   0x0885 / 0x0886 : prendre / rendre la main (statue ou mouette : 0x02412AF4 et 0x02220328, son de système) ;
#   0x6921 : jarre brisée (table de sons 0x100411C8 : 0x6921, 0x6927, 0x691C, 0x6919) ;
#   0x2814 : boomerang en vol (0x020CEEE0) ; 0x087A : grande jarre de magie ramassée (0x0217E064, système) ;
#   0x695D : fée ramassée (0x02233F1C) ; 0x08A5 : bonne réponse d'un mini-jeu (0x0220F9E0, système) ;
#   0x08F0 : sifflet de départ (0x0229746C, système).
SANS_POS = 0x02
RECETTES_NATIF = (
    (0x03EB, 0x03EC, 0x69E0, 0),          # 8 invocation
    (0x0000, 0x0015, 0x0885, STRIPES | SANS_POS),   # 9 possession d'un monstre
    (0x0000, 0x0015, 0x0886, STRIPES | SANS_POS),   # 10 relâche
    (0x03EB, 0x03EC, 0x6921, 0),          # 11 fiole brisée
    (0x0000, 0x0000, 0x2814, 0),          # 12 fiole lancée
    (0x0000, 0x0000, 0x087A, SANS_POS),   # 13 fusion
    (0x0000, 0x0000, 0x695D, 0),          # 14 coéquipier relevé
    (0x0000, 0x0000, 0x08A5, SANS_POS),   # 15 balise de course franchie
    (0x0000, 0x0000, 0x08F0, SANS_POS),   # 16 appel du chant de ralliement
)
PREMIERE_NATIVE = N_RECETTES
N_RECETTES_NATIF = N_RECETTES + len(RECETTES_NATIF)
RECETTE_NATIF = {"invoque": 8, "possede": 9, "lache": 10, "bris": 11, "lancer": 12, "fusion": 13, "releve": 14,
                 "balise": 15, "ralliement": 16}
SONS_NATIF = frozenset({0x69E0, 0x0885, 0x0886, 0x6921, 0x2814, 0x087A, 0x695D, 0x08A5, 0x08F0})
SONS_SYSTEME = frozenset({0x0885, 0x0886, 0x087A, 0x08A5, 0x08F0})    # joués sans position, et seulement eux
MOD_NATIF = 66                            # jeu/mailbox.py version_mod_natif : 0.66.0 et plus


def table_natif(recettes=RECETTES_NATIF) -> bytes:
    """Octets de la table ``natives`` du mod (même format que ``table_pack``), après les mêmes refus."""
    out = bytearray()
    for fx1, fx2, son, dr in recettes:
        for fx in (fx1, fx2):
            if fx and (fx in INTERDITS or not 0 < fx < EFFET_MAX):
                raise ValueError(f"effet 0x{fx:X} refusé")
        if son not in SONS_NATIF:
            raise ValueError(f"son 0x{son:X} hors liste")
        if dr & ~(STRIPES | SANS_POS) or (dr & STRIPES and not fx2) or bool(dr & SANS_POS) != (son in SONS_SYSTEME):
            raise ValueError("drapeaux invalides")
        out += struct.pack(">HHHBB", fx1, fx2, son, dr, 0)
    return bytes(out)


def recette_de(quoi: str, version_mod: int = 0) -> int | None:
    """Recette pour un effet de synchro/hanteurs.py, ou None (pas de recette : fumée). ``version_mod`` : celle du mod
    natif (0 : pack Cemu) ; à partir de MOD_NATIF, la recette native (son choisi) passe devant celle du pack."""
    if version_mod >= MOD_NATIF and quoi in RECETTE_NATIF:
        return RECETTE_NATIF[quoi]
    r = RECETTE.get(quoi)
    return r if r is not None and 0 <= r < N_RECETTES else None


def position_ok(pos) -> bool:
    """La position passera les gardes du pack (trois nombres finis, |c| < 2^20)."""
    try:
        p = [float(v) for v in pos]
    except (TypeError, ValueError):
        return False
    return len(p) == 3 and all(abs(v) < COORD_MAX for v in p)      # NaN : comparaison fausse, refusé
