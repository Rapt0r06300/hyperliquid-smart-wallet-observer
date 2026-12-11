"""Index optionnel de fragments book_l2, reutilisable entre listes de marches."""
import gzip
import json
from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict, defaultdict
from itertools import chain
from pathlib import Path

from hl_observer.backtesting import coffre_tranches as ct
from hl_observer.backtesting.coffre_index_experimental import IndexRefuse, _verifier_sha


class IndexParMarche:
    def __init__(self, path, sha):
        self.path, self.sha=path,sha
        avant=_verifier_sha(path,sha)
        self.total=0
        self.sans_horloge=Counter()
        self.by_coin=defaultdict(list)
        octets=0
        with ct.ouvrir_lecture(path,'rt',encoding='utf-8') as f:
            for rang, brut in enumerate(f):
                if not brut.strip(): continue
                # 10/12/2026 : le flux strict refuse TOUT le lot pour une ligne illisible, sans marché ou sans horloge ;
                # l'index ne sert donc jamais un tel lot : il rend la main au flux, qui refuse avec le bon motif.
                try:
                    row=json.loads(brut)
                except ValueError:
                    raise ValueError('REPLI_FLUX_STRICT') from None
                if not isinstance(row,dict): raise ValueError('REPLI_FLUX_STRICT')
                self.total+=1
                if self.total>200_000: raise ValueError('LIMITE_LIGNES')
                coin=row.get('coin')
                if not isinstance(coin,str) or not coin: raise ValueError('REPLI_FLUX_STRICT')
                ts=ct.instant_de(row,'book_l2')
                if ts is None: raise ValueError('REPLI_FLUX_STRICT')
                buf=brut.encode('utf-8')
                octets+=len(buf)
                if octets>96*1024**2: raise ValueError('LIMITE_OCTETS')
                self.by_coin[coin].append((ts,rang,buf))
        for seq in self.by_coin.values(): seq.sort()
        if _verifier_sha(path,sha)!=avant: raise ValueError('SOURCE_MODIFIEE')
        self.payload_bytes=octets
    def lire(self, coins, t0, t1, audit):
        _verifier_sha(self.path,self.sha)
        hits=[]
        sans=sum(self.sans_horloge[c] for c in coins)
        vus=sans
        for c in coins:
            seq=self.by_coin.get(c,())
            vus+=len(seq)
            debut=bisect_left(seq,(t0,-1,b''))
            fin=bisect_right(seq,(t1,float('inf'),b''))
            hits.extend((rang,buf) for _,rang,buf in seq[debut:fin])
        # 11/12/2026 : le flux strict compte aussi les lots ouverts et les lignes invalides ; l'index ne sert qu'un lot
        # entierement valide (sinon REPLI_FLUX_STRICT a la construction) : un lot ouvert, aucune ligne invalide.
        audit.update(shards_lus=1,shards_ouverts=1,lignes_invalides=0,shards_refuses=[],lignes_sans_horloge=sans,
                     lignes_hors_coin=self.total-vus,lignes_hors_fenetre=vus-sans-len(hits))
        for _,raw in sorted(hits): yield json.loads(raw)


class LecteurCarnetsIndexe:
    """Cache de rejeu limite a deux fragments et construit seulement a la relecture.

    Le premier carnet exploitable empeche le lecteur appelant d'abandonner au
    milieu du fragment ; sinon le flux classique conserve les compteurs du prefixe.
    """
    def __init__(self):
        self.stats = Counter()
        self._vus = OrderedDict()
        self._cache = OrderedDict()
        self._hors_budget = set()

    def flux(self, root, shards, *, famille, coins=None, debut_ms=None, fin_ms=None,
             verifier_sha=True, compteurs=None):
        config = dict(famille=famille, coins=coins, debut_ms=debut_ms, fin_ms=fin_ms,
                      verifier_sha=verifier_sha, compteurs=compteurs)
        if famille != 'book_l2' or not coins or not verifier_sha or debut_ms is None or fin_ms is None:
            yield from ct.flux(root, shards, **config)
            return
        c = compteurs if compteurs is not None else {}
        config['compteurs'] = c
        champs = ('shards_lus', 'shards_ouverts', 'lignes_invalides', 'lignes_sans_horloge', 'lignes_hors_coin',
                  'lignes_hors_fenetre')
        for champ in champs:
            c.setdefault(champ, 0)
        c.setdefault('shards_refuses', [])
        racine = Path(root).resolve()
        marches = tuple(sorted({str(coin) for coin in coins}))
        for e in shards or ():
            rel, sha = str(e.get('shard') or ''), e.get('sha256')
            if not isinstance(sha, str) or len(sha) != 64:
                yield from ct.flux(root, [e], **config)
                continue
            key = racine, rel, sha
            if key not in self._vus:
                self._vus[key] = None
                if len(self._vus) > 2048:
                    ancien, _ = self._vus.popitem(last=False)
                    self._hors_budget.discard(ancien)
                yield from ct.flux(root, [e], **config)
                continue
            self._vus.move_to_end(key)
            if key in self._hors_budget:
                yield from ct.flux(root, [e], **config)
                continue
            audit = {}
            try:
                ix = self._cache.get(key)
                if ix is None:
                    path = (racine / rel).resolve()
                    path.relative_to(racine)
                    if path.stat().st_size > 12 * 1024**2:
                        raise ValueError('LIMITE_FICHIER')
                    while len(self._cache) >= 2:
                        self._cache.popitem(last=False)
                    ix = IndexParMarche(path, sha)
                    self._cache[key] = ix
                    self.stats['constructions'] += 1
                self._cache.move_to_end(key)
                source = ix.lire(marches, int(debut_ms), int(fin_ms), audit)
                first = next(source, None)
            except IndexRefuse as erreur:
                if str(erreur) == 'SHA_DIVERGENT':
                    self._cache.pop(key, None)
                    c['shards_refuses'].append({'shard': rel, 'motif': 'SHA_DIVERGENT'})
                    continue
                yield from ct.flux(root, [e], **config)
                continue
            except (OSError, EOFError, gzip.BadGzipFile, ValueError):
                self._hors_budget.add(key)
                yield from ct.flux(root, [e], **config)
                continue
            if first is not None and any(first.get(k) is None for k in ('bid', 'ask', 'capacity_usd')):
                source.close()
                self.stats['replis_prefixe'] += 1
                yield from ct.flux(root, [e], **config)
                continue
            self.stats['lectures_indexees'] += 1
            for champ in champs:
                c[champ] += audit[champ]
            if first is not None:
                yield from chain((first,), source)
