"""PROXY protocol v2 (HAProxy) : la vraie adresse d'un joueur quand le serveur est derrière un relais.

Un relais TCP (HAProxy, Traefik, nginx « stream », un tunnel d'hébergeur…) ouvre lui-même la connexion vers le
serveur : sans rien de plus, le serveur ne voit que l'adresse du relais, et tous les joueurs semblent venir du même
endroit (blocage d'adresse, limite de connexions par adresse, « hôte » refusé depuis Internet : tout serait faussé).
Avec le PROXY protocol, le relais écrit, AVANT le premier octet du joueur, un petit en-tête binaire qui donne
l'adresse d'origine. Ce module le lit.

Activé seulement par --proxy-protocol (ou WWMP_PROXY_PROTOCOL=1). Le mode est STRICT, comme le demande la
spécification (https://www.haproxy.org/download/2.9/doc/proxy-protocol.txt) : jamais de détection automatique.
* option absente : aucun en-tête n'est lu (un relais qui en envoie un verrait sa connexion refusée comme du charabia) ;
* option présente : TOUTE connexion doit commencer par l'en-tête v2, sinon elle est fermée. Une connexion directe
  (réseau local, sans relais) ne marche donc plus : sinon n'importe qui joignant le port en direct pourrait écrire
  l'adresse de son choix. Le port ne doit être joignable que par le relais.

En-tête v2 : 12 octets de signature, 1 octet version (4 bits hauts = 2) et commande (0 LOCAL, 1 PROXY), 1 octet
famille et transport (0x11 TCP sur IPv4, 0x21 TCP sur IPv6…), 2 octets de longueur (gros-boutiste), puis les adresses
(IPv4 : 4 + 4 + 2 + 2 octets ; IPv6 : 16 + 16 + 2 + 2) et d'éventuels champs TLV, ignorés. LOCAL (contrôle de santé
du relais lui-même) ou une famille sans adresse : on garde l'adresse de la connexion.

La version 1 (texte, « PROXY TCP4 … ») n'est pas lue : règle le relais sur la version 2.
"""
from __future__ import annotations

import asyncio
import ipaddress
import struct

SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"
ATTENTE = 5.0              # s laissées au relais pour écrire son en-tête (il l'écrit dès la connexion)
LONGUEUR_MAX = 2048        # adresses + TLV : au-delà, refusé (la spécification permet 65535, aucun relais n'en a besoin)
ENV = "WWMP_PROXY_PROTOCOL"
OUI = ("1", "oui", "true", "yes", "on")


class ErreurProxy(Exception):
    """En-tête absent ou mal formé. ``silence`` : connexion fermée sans rien écrire (contrôle de santé de Docker)."""

    def __init__(self, message: str, silence: bool = False):
        super().__init__(message)
        self.silence = silence


def demande(option: bool, env: dict) -> bool:
    """--proxy-protocol, ou la variable WWMP_PROXY_PROTOCOL (Docker)."""
    return bool(option) or str(env.get(ENV, "")).strip().lower() in OUI


def decoder(tete: bytes, corps: bytes) -> tuple[str, int] | None:
    """(adresse, port) d'origine, ou None : garder l'adresse de la connexion (LOCAL, famille sans adresse).
    ``tete`` : les 16 premiers octets ; ``corps`` : les octets qui suivent, de la longueur annoncée."""
    if len(tete) != 16 or tete[:12] != SIGNATURE:
        raise ErreurProxy("pas d'en-tête PROXY protocol v2")
    if tete[12] >> 4 != 2:
        raise ErreurProxy(f"version {tete[12] >> 4} du PROXY protocol inconnue (2 attendue)")
    commande, famille = tete[12] & 0x0F, tete[13] >> 4
    if len(corps) != struct.unpack(">H", tete[14:16])[0]:
        raise ErreurProxy("en-tête PROXY tronqué")
    if commande == 0:                      # LOCAL : le relais parle pour lui-même
        return None
    if commande != 1:
        raise ErreurProxy(f"commande PROXY {commande} inconnue")
    if famille == 1:                       # IPv4
        if len(corps) < 12:
            raise ErreurProxy("en-tête PROXY tronqué (adresses IPv4)")
        return str(ipaddress.IPv4Address(corps[0:4])), struct.unpack(">H", corps[8:10])[0]
    if famille == 2:                       # IPv6
        if len(corps) < 36:
            raise ErreurProxy("en-tête PROXY tronqué (adresses IPv6)")
        ip = ipaddress.IPv6Address(corps[0:16])
        return str(ip.ipv4_mapped or ip), struct.unpack(">H", corps[32:34])[0]
    return None                            # UNSPEC, socket Unix : pas d'adresse utilisable


async def lire(reader: asyncio.StreamReader, attente: float | None = None) -> tuple[str, int] | None:
    """Lit l'en-tête v2 au début d'une connexion. Lève ErreurProxy s'il manque ou s'il est mal formé."""
    attente = ATTENTE if attente is None else attente
    try:
        tete = await asyncio.wait_for(reader.readexactly(16), attente)
        if tete[:12] != SIGNATURE:
            raise ErreurProxy("pas d'en-tête PROXY protocol v2 (connexion directe, ou relais réglé sans « proxy "
                              "protocol » ou en version 1)")
        n = struct.unpack(">H", tete[14:16])[0]
        if n > LONGUEUR_MAX:
            raise ErreurProxy(f"en-tête PROXY trop long ({n} octets)")
        corps = await asyncio.wait_for(reader.readexactly(n), attente)
    except asyncio.IncompleteReadError as e:
        raise ErreurProxy("connexion fermée avant la fin de l'en-tête PROXY", silence=not e.partial)
    except asyncio.TimeoutError:
        raise ErreurProxy(f"pas d'en-tête PROXY protocol v2 reçu en {attente:.0f} s (connexion directe ? le serveur "
                          "est lancé avec --proxy-protocol : seul le relais peut s'y connecter)")
    except (ConnectionError, OSError) as e:
        raise ErreurProxy(f"erreur réseau pendant l'en-tête PROXY ({e.__class__.__name__})", silence=True)
    return decoder(tete, corps)


def entete(origine: tuple[str, int] | None, destination: tuple[str, int] = ("0.0.0.0", 0), tlv: bytes = b"") -> bytes:
    """Fabrique un en-tête v2 (essais, diagnostic). ``origine`` None : commande LOCAL."""
    if origine is None:
        return SIGNATURE + bytes((0x20, 0x00)) + struct.pack(">H", len(tlv)) + tlv
    src, dst = ipaddress.ip_address(origine[0]), ipaddress.ip_address(destination[0])
    if src.version != dst.version:
        dst = ipaddress.ip_address("0.0.0.0" if src.version == 4 else "::")
    corps = src.packed + dst.packed + struct.pack(">HH", origine[1], destination[1]) + tlv
    return SIGNATURE + bytes((0x21, 0x11 if src.version == 4 else 0x21)) + struct.pack(">H", len(corps)) + corps
