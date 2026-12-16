#!/usr/bin/env python3
"""
MODELO DE BONOS NFL 2026  ·  probabilidad + riesgo "estilo Burry"
=================================================================

Qué hace
--------
Para cada jugador que persigue un bono de contrato (yardas, recepciones,
touchdowns, capturas) simula los partidos que le quedan miles de veces y
cuenta en cuántas simulaciones llega a la meta. Eso da una probabilidad de
0 a 1, igual que el área de riesgos de un banco calcula la probabilidad de
que un crédito no se pague.

Datos 100 % públicos y gratis: nflverse (librería nflreadpy). Se actualizan
cada semana, así que basta volver a correr el script para "re-entrenar".
Las metas y los montos de los bonos vienen de Spotrac, Action Network,
Dimers y Yahoo/Front Office Sports (ver incentivos.csv).

Cómo simula un partido
----------------------
1. Toma los partidos reales del jugador en 2026. Los recientes pesan más
   (VIDA_MEDIA): un partido de hace 6 semanas cuenta la mitad.
2. Ajusta por el rival: qué tanto permite esa defensa a esa posición
   (o cuántas capturas permite esa ofensiva), a medio camino entre
   "creerle 100 %" y "ignorarlo" (PESO_RIVAL).
3. Yardas: re-muestrea partidos reales + un poco de ruido (bootstrap).
   Conteos (recepciones, TD, capturas): Poisson / binomial negativa.
4. Disponibilidad: cada semana hay un 15 % de que el partido "no cuente"
   (lesión, descanso, pierde el rol). Si ya se perdió uno, es más probable
   que se pierda el siguiente. Si el reporte de lesiones dice Out /
   Doubtful / Questionable, se usa.

¿Le atina? (backtest)
---------------------
`--backtest` congela la temporada 2025 en las semanas 12-15, pronostica
~3,000 metas de titulares y compara con lo que pasó. La primera versión
(5 % de riesgo por partido) era demasiado optimista: cuando decía 78 %, se
cumplía 63 %. Con la perilla en 15 % quedó calibrado, mejoró también en
semanas que no usó para ajustarse, y le gana a "proyectar el ritmo" y a
"decir siempre el promedio". El resultado se guarda en calibracion.json.

La óptica de Michael Burry (las 6 capas)
----------------------------------------
Burry ganó en 2007-08 porque leyó lo que nadie leía (los prospectos y los
créditos uno por uno), no se creyó la calificación de la etiqueta, apostó
contra el consenso solo cuando sus datos eran mejores, y aun teniendo razón
casi quiebra por el momento: tuvo que sobrevivir hasta que el mercado le
diera la razón. Traducido a este modelo:

  1. LETRA CHIQUITA   – ¿Es bono en efectivo o escalador del salario del año
                        siguiente? ¿Los niveles se suman o solo cuenta el
                        más alto? ¿Hay condición de playoffs? Se usa el valor
                        INCREMENTAL, no el titular.
  2. DATOS DE FONDO   – "Le faltan 20 yardas" es la etiqueta (la calificación
     vs. TITULAR        AAA). Lo de fondo es: ¿en cuántos de sus partidos
                        realmente hizo 20 yardas? Columna "%juegos_bastan".
  3. PRUEBA DE ESTRÉS – Se repite todo con el doble de riesgo y 50 % de
                        probabilidad de que descanse en la semana 18.
                        "Fragilidad" = cuánto cae la probabilidad.
  4. MERCADO vs MODELO – El momio de la casa trae una probabilidad escondida.
                        Solo hay ventaja si la tuya es mayor.
  5. MARGEN DE         – No basta con ganarle al mercado por poquito: se exige
     SEGURIDAD          ventaja mínima (MARGEN_SEGURIDAD) antes de apostar.
  6. SOBREVIVIR       – Tamaño de apuesta con Kelly fraccional (1/4): aunque
                        tengas razón, una mala racha no te saca del juego.

Uso
---
    pip install nflreadpy numpy
    python modelo_bonos_nfl.py                    # pronóstico de esta semana (consola + CSV)
    python modelo_bonos_nfl.py --web ../docs/data # además escribe modelo.json para la página
    python modelo_bonos_nfl.py --backtest         # re-calibra con la temporada pasada (~1 min)

En el repo, GitHub Actions lo corre solo de martes a viernes; los totales, el
calendario y el reporte de lesiones se actualizan solos.

Para agregar jugadores o momios, edita incentivos.csv (una fila por bono; las
columnas mercado_* son opcionales, ver Hunter Henry como ejemplo).
"""

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl
import nflreadpy as nfl

BASE = Path(__file__).resolve().parent  # incentivos.csv y calibracion.json viven junto al script

# ----------------------------------------------------------------------------
# PARÁMETROS DEL MODELO
# ----------------------------------------------------------------------------
TEMPORADA = 2026
SIMS = 20_000
SEMILLA = 2026
VIDA_MEDIA = 6          # semanas; peso de un partido = 0.5 ** (antigüedad / VIDA_MEDIA)
PESO_RIVAL = 0.5        # 0 = ignorar rival, 1 = creerle 100 % a lo que permite su defensa
RUIDO_YARDAS = 0.15     # ruido multiplicativo para no copiar el pasado exacto
P_FALTA = 0.15          # prob. de que un partido "no cuente": lesión, descanso o pierde el rol.
                        # Arrancó en 0.05 y el backtest 2025 mostró que eso era demasiado optimista;
                        # `python modelo_bonos_nfl.py --backtest` lo vuelve a ajustar (calibracion.json)
P_SIGUE_FUERA = 0.60    # si se perdió el anterior, prob. de perderse el siguiente
P_JUEGA_SEGUN_REPORTE = {"Out": 0.0, "Doubtful": 0.25, "Questionable": 0.70}

# Capa Burry
ESTRES = {"multiplica_p_falta": 2.0, "p_descanso_sem18": 0.50}
MARGEN_SEGURIDAD = 0.05   # ventaja mínima (5 puntos porcentuales) para apostar
FRACCION_KELLY = 0.25     # 1/4 de Kelly
BANCA = 1_000             # lo que el grupo arriesga en total (pesos, fichas, puntos…)
VIG = 0.045               # comisión aproximada de la casa

# ----------------------------------------------------------------------------
# INCENTIVOS: se editan en incentivos.csv (una fila por bono)
#   paga        = lo que dice el titular
#   incremental = lo que realmente se gana de más si llega (capa 1, letra chiquita);
#                 vacío = igual a paga
#   mercado_*   = opcional: un momio de la casa para comparar (ver Hunter Henry)
# ----------------------------------------------------------------------------
def cargar_incentivos(ruta=None):
    ruta = Path(ruta) if ruta else BASE / "incentivos.csv"
    num = lambda v, t=float: t(float(v)) if str(v).strip() not in ("", "None") else None
    lista = []
    with open(ruta, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            paga = num(r["paga"], int)
            mercado = None
            if (r.get("mercado_momio") or "").strip():
                mercado = dict(linea=num(r["mercado_linea"]), momio=num(r["mercado_momio"], int),
                               casa=r.get("mercado_casa", ""), desc=r.get("mercado_desc", ""))
            lista.append(dict(jugador=r["jugador"].strip(), alias=(r.get("alias") or r["jugador"]).strip(),
                              stat=r["stat"].strip(), meta=num(r["meta"]), paga=paga,
                              incremental=num(r.get("incremental"), int) or paga,
                              letra=r.get("letra", ""), fuente=r.get("fuente", ""), mercado=mercado))
    return lista


ETIQUETA = {
    "receiving_yards": "yds recibiendo", "receptions": "recepciones",
    "receiving_tds": "TD recibiendo", "rushing_yards": "yds por tierra",
    "rushing_tds": "TD por tierra", "def_sacks": "capturas",
    "scrimmage_yards": "yds totales",
}
TIPO = {  # yardas -> bootstrap; conteo -> Poisson / binomial negativa
    "receiving_yards": "yardas", "rushing_yards": "yardas", "scrimmage_yards": "yardas",
    "receptions": "conteo", "receiving_tds": "conteo", "rushing_tds": "conteo", "def_sacks": "conteo",
}

# ----------------------------------------------------------------------------
# DATOS
# ----------------------------------------------------------------------------
def cargar_datos():
    ps = (nfl.load_player_stats([TEMPORADA])
          .filter(pl.col("season_type") == "REG")
          .with_columns((pl.col("rushing_yards").fill_null(0) + pl.col("receiving_yards").fill_null(0))
                        .alias("scrimmage_yards")))
    sch = nfl.load_schedules([TEMPORADA]).filter(pl.col("game_type") == "REG")
    try:
        inj = nfl.load_injuries([TEMPORADA])
    except Exception:
        inj = None
    return ps, sch, inj


def factores_rival(ps, stat, grupo):
    """Multiplicador por rival: >1 = defensa que permite más que el promedio."""
    if stat == "def_sacks":  # para un pass rusher el 'rival' es la línea ofensiva contraria
        g = ps.group_by(["team", "game_id"]).agg(pl.col("sacks_suffered").fill_null(0).sum().alias("v"))
        t = g.group_by("team").agg(pl.col("v").mean())
    else:
        g = (ps.filter(pl.col("position_group") == grupo)
             .group_by(["opponent_team", "game_id"]).agg(pl.col(stat).fill_null(0).sum().alias("v")))
        t = g.group_by("opponent_team").agg(pl.col("v").mean()).rename({"opponent_team": "team"})
    liga = t["v"].mean()
    return {r["team"]: 1 + PESO_RIVAL * (r["v"] / liga - 1) for r in t.iter_rows(named=True)}


def calendario_restante(sch, equipo):
    pend = sch.filter(pl.col("home_score").is_null() &
                      ((pl.col("home_team") == equipo) | (pl.col("away_team") == equipo))).sort("week")
    juegos = []
    for r in pend.iter_rows(named=True):
        local = r["home_team"] == equipo
        rival = r["away_team"] if local else r["home_team"]
        sp = r["spread_line"]
        favorito_por = None if sp is None else (sp if local else -sp)
        juegos.append(dict(semana=r["week"], rival=rival, local=local, favorito_por=favorito_por))
    jugados = sch.filter(pl.col("home_score").is_not_null() &
                         ((pl.col("home_team") == equipo) | (pl.col("away_team") == equipo)))
    ultima_semana_equipo = jugados["week"].max()
    return juegos, ultima_semana_equipo


# ----------------------------------------------------------------------------
# SIMULACIÓN
# ----------------------------------------------------------------------------
def simular(vals, pesos, tipo, escala, factores, p_primero, semanas, p_falta, p_desc18, rng, sims=SIMS):
    n = len(factores)
    SIMS_ = sims
    # disponibilidad (cadena de Markov: lesión hoy -> más probable faltar mañana)
    A = np.zeros((SIMS_, n), dtype=bool)
    prev = rng.random(SIMS_) < p_primero
    A[:, 0] = prev
    for j in range(1, n):
        p = np.where(prev, 1 - p_falta, 1 - P_SIGUE_FUERA)
        prev = rng.random(SIMS_) < p
        A[:, j] = prev
    if p_desc18 > 0 and semanas and semanas[-1] == 18:
        A[:, -1] &= rng.random(SIMS_) >= p_desc18

    f = np.asarray(factores)
    if tipo == "yardas":
        idx = rng.choice(len(vals), size=(SIMS_, n), p=pesos)
        ruido = rng.lognormal(-RUIDO_YARDAS ** 2 / 2, RUIDO_YARDAS, size=(SIMS_, n))
        D = vals[idx] * f * ruido
    else:
        x = vals * escala
        mu = float((pesos * x).sum())
        n_eff = 1 / float((pesos ** 2).sum())
        var = float((pesos * (x - mu) ** 2).sum()) * n_eff / max(n_eff - 1, 1)
        mu_j = np.maximum(mu * f, 1e-6)
        if var > mu * 1.05:  # sobre-dispersión -> binomial negativa (Poisson-gamma)
            r = mu ** 2 / (var - mu)
            lam = rng.gamma(r, 1.0, size=(SIMS_, n)) * (mu_j / r)
        else:
            lam = np.broadcast_to(mu_j, (SIMS_, n))
        D = rng.poisson(lam) / escala
    return D, A


def prob_por_semana(vals, semanas_j, stat, factores, semanas, falta, p_primero, rng,
                    sims=SIMS, p_falta=P_FALTA, p_desc18=0.0, vida_media=VIDA_MEDIA):
    """Devuelve (prob. acumulada de llegar a la meta tras cada partido, draws, disponibilidad)."""
    pesos = 0.5 ** ((semanas_j.max() - semanas_j) / vida_media)
    pesos = pesos / pesos.sum()
    escala = 2.0 if stat == "def_sacks" else 1.0  # capturas en medias
    D, A = simular(vals, pesos, TIPO[stat], escala, factores, p_primero, semanas, p_falta, p_desc18, rng, sims)
    logra = np.cumsum(D * A, axis=1) >= falta - 1e-9
    return logra.mean(axis=0), D, A


def prob_implicita(momio):
    return 100 / (momio + 100) if momio > 0 else -momio / (-momio + 100)


def decimal(momio):
    return 1 + (momio / 100 if momio > 0 else 100 / -momio)


# ----------------------------------------------------------------------------
# PRINCIPAL
# ----------------------------------------------------------------------------
def perillas():
    """Usa las perillas del último backtest si existe calibracion.json."""
    ruta = BASE / "calibracion.json"
    if ruta.exists():
        c = json.load(open(ruta, encoding="utf-8"))
        return c["p_falta"], c["vida_media"], f"calibrado con backtest {c['temporada']} ({c['metas']:,} metas)"
    return P_FALTA, VIDA_MEDIA, "perillas por defecto"


def main(web_dir=None):
    rng = np.random.default_rng(SEMILLA)
    p_falta, vida_media, origen = perillas()
    INCENTIVOS = cargar_incentivos()
    ps, sch, inj = cargar_datos()
    semana_actual = sch.filter(pl.col("home_score").is_null())["week"].min()
    if semana_actual is None:  # terminó la temporada regular
        semana_actual = int(sch["week"].max()) + 1
    reporte = {}
    if inj is not None:
        for r in inj.filter(pl.col("week") == semana_actual).iter_rows(named=True):
            if r["report_status"]:
                reporte[r["gsis_id"]] = r["report_status"]

    cache_factores = {}
    filas, mercado_filas = [], []

    for b in INCENTIVOS:
        dj = ps.filter(pl.col("player_display_name") == b["jugador"]).sort("week")
        if dj.height == 0:
            print(f"  (sin datos para {b['jugador']})")
            continue
        equipo = dj["team"][-1]
        grupo = dj["position_group"][-1]
        pid = dj["player_id"][-1]
        stat = b["stat"]
        vals = dj[stat].fill_null(0).to_numpy().astype(float)
        semanas_j = dj["week"].to_numpy()
        lleva = float(vals.sum())
        falta = b["meta"] - lleva
        juegos, ult_eq = calendario_restante(sch, equipo)
        ult_j = int(semanas_j.max())

        base = dict(clave=f"{b['alias']}|{stat}|{b['meta']:g}", jugador=b["alias"], equipo=equipo,
                    stat=stat, meta_num=b["meta"], meta=f"{b['meta']:,g} {ETIQUETA[stat]}",
                    lleva=lleva, falta=max(falta, 0), paga_titular=b["paga"],
                    paga_incremental=b["incremental"], letra_chiquita=b["letra"], fuente=b["fuente"])
        if falta <= 0:
            filas.append({**base, "p_final": 1.0, "semanas": [], "p_por_semana": [], "alertas": "YA LO COBRÓ"})
            continue
        if not juegos:
            filas.append({**base, "p_final": 0.0, "semanas": [], "p_por_semana": [],
                          "alertas": "sin partidos restantes: no lo cobró"})
            continue

        clave = (stat, grupo)
        if clave not in cache_factores:
            cache_factores[clave] = factores_rival(ps, stat, grupo)
        fr = cache_factores[clave]
        factores = [fr.get(g["rival"], 1.0) for g in juegos]
        semanas = [g["semana"] for g in juegos]

        # disponibilidad del primer partido
        alertas = []
        estado = reporte.get(pid)
        if estado in P_JUEGA_SEGUN_REPORTE:
            p_primero = P_JUEGA_SEGUN_REPORTE[estado]
            alertas.append(f"reporte: {estado}")
        elif ult_eq is not None and ult_j < ult_eq:
            p_primero = 1 - P_SIGUE_FUERA
            alertas.append("no jugó el último partido")
        else:
            p_primero = 1 - p_falta

        p_sem, D, A = prob_por_semana(vals, semanas_j, stat, factores, semanas, falta, p_primero, rng,
                                      p_falta=p_falta, vida_media=vida_media)
        p_estres_sem, _, _ = prob_por_semana(vals, semanas_j, stat, factores, semanas, falta,
                                             p_primero, rng, vida_media=vida_media,
                                             p_falta=min(p_falta * ESTRES["multiplica_p_falta"], 0.9),
                                             p_desc18=ESTRES["p_descanso_sem18"])
        p_estres = float(p_estres_sem[-1])

        # capa 2: titular vs datos de fondo
        prom = lleva / len(vals)
        pct_bastan = float((vals >= falta).mean())

        p_final = float(p_sem[-1])
        fragilidad = p_final - p_estres
        if len(p_sem) >= 2 and p_final - p_sem[-2] >= 0.15:
            alertas.append("depende de la sem 18")
        if fragilidad >= 0.15:
            alertas.append("frágil ante lesión/descanso")
        fav = juegos[0]["favorito_por"] if juegos else None
        if fav is not None and fav >= 10:
            alertas.append(f"favorito por {fav:g}: puede salir temprano")
        if falta <= prom and pct_bastan < 0.65:
            alertas.append(f"el promedio engaña: solo {pct_bastan:.0%} de sus juegos alcanzan")

        sem_mediana = next((s for s, p in zip(semanas, p_sem) if p >= 0.5), None)
        fila = {**base,
                "prom_juego": round(prom, 1),
                "pct_juegos_bastan": round(pct_bastan, 2),
                "juegos_rest": len(juegos),
                "rival_sem": juegos[0]["rival"] if juegos else "",
                "factor_rival": round(factores[0], 2) if factores else None,
                **{f"p_sem{s}": round(float(p), 3) for s, p in zip(semanas, p_sem)},
                "semanas": semanas,
                "p_por_semana": [round(float(p), 3) for p in p_sem],
                "p_final": round(p_final, 3),
                "p_estres": round(p_estres, 3),
                "fragilidad": round(fragilidad, 3),
                "semana_probable": sem_mediana,
                "valor_esperado": round(p_final * b["incremental"]),
                "alertas": "; ".join(alertas)}
        filas.append(fila)

        # capas 4-6: mercado vs modelo, margen de seguridad, Kelly fraccional
        m = b["mercado"]
        if m:
            p_mod = float((D[:, 0] >= m["linea"]).mean())  # condicionado a que juegue (si no, se anula la apuesta)
            p_imp = prob_implicita(m["momio"])
            p_justa = p_imp / (1 + VIG)
            dec = decimal(m["momio"])
            ventaja = p_mod - p_justa
            bb = dec - 1
            kelly = max(0.0, (bb * p_mod - (1 - p_mod)) / bb)
            apostar = ventaja >= MARGEN_SEGURIDAD
            mercado_filas.append(dict(
                clave=base["clave"], jugador=b["alias"], apuesta=m["desc"], casa=m["casa"], momio=f"{m['momio']:+d}",
                p_mercado=round(p_justa, 3), p_modelo=round(p_mod, 3), ventaja=round(ventaja, 3),
                valor_esperado_x_peso=round(p_mod * bb - (1 - p_mod), 3),
                pasa_margen=apostar,
                monto_sugerido=round(kelly * FRACCION_KELLY * BANCA) if apostar else 0))

    if web_dir:
        exportar_web(web_dir, filas, mercado_filas, semana_actual, p_falta, vida_media, origen)

    res = pl.DataFrame([{k: v for k, v in f.items() if k not in ("semanas", "p_por_semana")} for f in filas],
                       infer_schema_length=None)
    pend = res.filter(pl.col("p_final") < 1).sort("p_final", descending=True)

    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(30)
    pl.Config.set_tbl_width_chars(260)
    pl.Config.set_fmt_str_lengths(70)
    pl.Config.set_tbl_hide_dataframe_shape(True)

    cols_sem = [c for c in pend.columns if c.startswith("p_sem")]
    print(f"\n=== BONOS NFL {TEMPORADA} · datos hasta la semana {semana_actual - 1} · {SIMS:,} simulaciones ===")
    print(f"    perillas: p_falta={p_falta}, vida_media={vida_media} ({origen})\n")
    print("1) PROBABILIDAD DE COBRAR (acumulada por semana)")
    print(pend.select(["jugador", "equipo", "meta", "lleva", "falta", "rival_sem", *cols_sem,
                       "p_final", "semana_probable"]))
    print("\n2) CAPA BURRY: titular vs datos de fondo, estrés y valor real")
    print(pend.select(["jugador", "meta", "prom_juego", "pct_juegos_bastan", "p_final", "p_estres",
                       "fragilidad", "paga_titular", "paga_incremental", "valor_esperado", "alertas"]))
    letra = pend.filter(pl.col("letra_chiquita") != "").select(["jugador", "meta", "letra_chiquita"])
    if letra.height:
        print("\n3) LETRA CHIQUITA")
        print(letra)
    if mercado_filas:
        print("\n4) MERCADO vs MODELO (margen de seguridad {:.0%}, 1/4 Kelly, banca {:,})".format(
            MARGEN_SEGURIDAD, BANCA))
        print(pl.DataFrame(mercado_filas))
    if cols_sem:
        print(f"\n5) QUINIELA: ¿qué se cumple primero? (prob. de lograrlo en la semana {semana_actual})")
        print(pend.sort(cols_sem[0], descending=True)
              .select(["jugador", "meta", cols_sem[0], "p_final"]).head(10))

    destino = Path(web_dir) if web_dir else Path(".")
    res.write_csv(destino / "resultados_bonos_nfl.csv")
    if mercado_filas:
        pl.DataFrame(mercado_filas).write_csv(destino / "mercado_vs_modelo.csv")
    print(f"\nGuardado en {destino}: resultados_bonos_nfl.csv" + (", mercado_vs_modelo.csv" if mercado_filas else ""))


def exportar_web(web_dir, filas, mercado_filas, semana_actual, p_falta, vida_media, origen):
    """Escribe modelo.json para la página (docs/data/modelo.json)."""
    out = Path(web_dir)
    out.mkdir(parents=True, exist_ok=True)
    ruta_cal = BASE / "calibracion.json"
    cal = json.load(open(ruta_cal, encoding="utf-8")) if ruta_cal.exists() else None
    datos = dict(
        generado=datetime.now(timezone.utc).isoformat(timespec="minutes"),
        temporada=TEMPORADA, semana=int(semana_actual), datos_hasta=int(semana_actual) - 1, sims=SIMS,
        perillas=dict(p_falta=p_falta, vida_media=vida_media, origen=origen),
        burry=dict(margen=MARGEN_SEGURIDAD, kelly=FRACCION_KELLY, banca=BANCA, vig=VIG, estres=ESTRES),
        incentivos=filas, mercado=mercado_filas, calibracion=cal)
    with open(out / "modelo.json", "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1, default=float)
    print(f"Página: {out / 'modelo.json'}")


# ----------------------------------------------------------------------------
# BACKTEST: ¿le atina? (calibración en la temporada anterior)
# ----------------------------------------------------------------------------
# Se "congela" la temporada pasada en la semana X, se inventan metas redondas
# al alcance (como los bonos reales: múltiplos de 50 yardas, 5 recepciones,
# 1 TD, 1 captura), se pronostica con el mismo modelo y se compara con lo que
# de verdad pasó. Un buen modelo de riesgo está CALIBRADO: de todo lo que dijo
# "80 %", se cumplió cerca del 80 %.
MIN_JUEGOS_BT = 10  # solo titulares regulares, como los que persiguen bonos de verdad
CANDIDATOS = {
    "receiving_yards": dict(grupos={"WR", "TE", "RB"}, paso=50, min_prom=25),
    "rushing_yards": dict(grupos={"RB"}, paso=50, min_prom=25),
    "receptions": dict(grupos={"WR", "TE", "RB"}, paso=5, min_prom=2),
    "receiving_tds": dict(grupos={"WR", "TE"}, paso=1, min_total=3),
    "rushing_tds": dict(grupos={"RB"}, paso=1, min_total=3),
    "def_sacks": dict(grupos={"DL", "LB"}, paso=1, min_total=3),
}


def _candidatos_backtest(temporada, cortes):
    ps = (nfl.load_player_stats([temporada]).filter(pl.col("season_type") == "REG")
          .with_columns((pl.col("rushing_yards").fill_null(0) + pl.col("receiving_yards").fill_null(0))
                        .alias("scrimmage_yards")))
    sch = nfl.load_schedules([temporada]).filter(pl.col("game_type") == "REG")
    stats = list(CANDIDATOS)
    finales = {r["player_id"]: r for r in
               ps.group_by("player_id").agg([pl.col(s).fill_null(0).sum() for s in stats]).iter_rows(named=True)}
    casos = []
    for corte in cortes:
        tr = ps.filter(pl.col("week") <= corte)
        fr_cache = {}
        for (pid,), dj in tr.sort("week").group_by(["player_id"]):
            if dj.height < MIN_JUEGOS_BT:
                continue
            equipo, grupo = dj["team"][-1], dj["position_group"][-1]
            semanas_j = dj["week"].to_numpy()
            pend = sch.filter((pl.col("week") > corte) &
                              ((pl.col("home_team") == equipo) | (pl.col("away_team") == equipo))).sort("week")
            juegos = [(r["week"], r["away_team"] if r["home_team"] == equipo else r["home_team"])
                      for r in pend.iter_rows(named=True)]
            if not juegos:
                continue
            ult_eq = sch.filter((pl.col("week") <= corte) &
                                ((pl.col("home_team") == equipo) | (pl.col("away_team") == equipo)))["week"].max()
            no_jugo_ultimo = semanas_j.max() < ult_eq
            for stat, reg in CANDIDATOS.items():
                if grupo not in reg["grupos"]:
                    continue
                vals = dj[stat].fill_null(0).to_numpy().astype(float)
                total, prom = vals.sum(), vals.mean()
                if prom < reg.get("min_prom", 0) or total < reg.get("min_total", 0) or prom <= 0:
                    continue
                m1 = (np.floor(total / reg["paso"]) + 1) * reg["paso"]
                for meta in (m1, m1 + reg["paso"]):
                    falta = meta - total
                    if not (0.2 <= falta / prom <= 4):
                        continue
                    if (stat, grupo) not in fr_cache:
                        fr_cache[(stat, grupo)] = factores_rival(tr, stat, grupo)
                    fr = fr_cache[(stat, grupo)]
                    casos.append(dict(corte=corte, pid=pid, stat=stat, vals=vals, semanas_j=semanas_j,
                                      factores=[fr.get(o, 1.0) for _, o in juegos],
                                      semanas=[w for w, _ in juegos], falta=falta, prom=prom,
                                      no_jugo_ultimo=no_jugo_ultimo,
                                      real=float(finales[pid][stat] >= meta)))
    return casos


def _evaluar(casos, rng, sims, p_falta, vida_media):
    p = np.empty(len(casos))
    for i, c in enumerate(casos):
        p_primero = 1 - P_SIGUE_FUERA if c["no_jugo_ultimo"] else 1 - p_falta
        ps_, _, _ = prob_por_semana(c["vals"], c["semanas_j"], c["stat"], c["factores"], c["semanas"],
                                    c["falta"], p_primero, rng, sims=sims, p_falta=p_falta, vida_media=vida_media)
        p[i] = ps_[-1]
    return p


def _tabla_calibracion(p, y):
    bordes = [0, 0.1, 0.3, 0.5, 0.7, 0.85, 0.95, 1.0001]
    filas = []
    for lo, hi in zip(bordes[:-1], bordes[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            filas.append(dict(rango=f"{lo:.0%}–{min(hi, 1):.0%}", metas=int(m.sum()),
                              modelo_dijo=round(float(p[m].mean()), 3), se_cumplio=round(float(y[m].mean()), 3)))
    return pl.DataFrame(filas)


def backtest(temporada=TEMPORADA - 1, cortes=(12, 13, 14, 15), sims=3000, archivo=None):
    archivo = archivo or BASE / "calibracion.json"
    import json
    pl.Config.set_tbl_hide_dataframe_shape(True)
    pl.Config.set_tbl_rows(30)
    casos = _candidatos_backtest(temporada, cortes)
    y = np.array([c["real"] for c in casos])
    corte_c = np.array([c["corte"] for c in casos])
    brier = lambda q, m=slice(None): float(np.mean((q[m] - y[m]) ** 2))
    evaluar = lambda pf, vm: _evaluar(casos, np.random.default_rng(SEMILLA), sims, pf, vm)

    P_INGENUO = 0.05  # la versión original del modelo
    p0 = evaluar(P_INGENUO, VIDA_MEDIA)
    ritmo = np.array([1.0 if c["prom"] * len(c["semanas"]) >= c["falta"] else 0.0 for c in casos])
    print(f"\n=== BACKTEST {temporada}: titulares congelados en semanas {list(cortes)} · {len(casos):,} metas ===")
    print(f"\nA) Modelo ingenuo (p_falta={P_INGENUO}): ¿cuando dice X %, se cumple X %?")
    print(_tabla_calibracion(p0, y))
    print("\nBrier score (0 = perfecto; menor es mejor)")
    print(f"  modelo ingenuo                 {brier(p0):.4f}")
    print(f"  regla del ritmo (sí/no)        {brier(ritmo):.4f}")
    print(f"  tasa base ({y.mean():.0%} siempre)       {brier(np.full_like(y, y.mean())):.4f}")

    # B) se ajustan las perillas SOLO con los primeros cortes...
    mitad = len(cortes) // 2
    ent = np.isin(corte_c, cortes[:mitad])
    pru = ~ent
    grid, preds = [], {}
    for pf in (0.05, 0.10, 0.15, 0.20, 0.25):
        for vm in (3, 6, 12):
            q = evaluar(pf, vm)
            preds[(pf, vm)] = q
            grid.append(dict(p_falta=pf, vida_media=vm, brier_entrena=round(brier(q, ent), 4),
                             brier_todo=round(brier(q), 4),
                             exceso_confianza=round(float(q.mean() - y.mean()), 3)))
    grid = pl.DataFrame(grid)
    mejor_ent = grid.sort("brier_entrena").row(0, named=True)
    print(f"\nB) Perillas ajustadas con cortes {list(cortes[:mitad])} (mejores 5)")
    print(grid.sort("brier_entrena").head(5))

    # C) ...y se prueban en los cortes que no vio (fuera de muestra)
    q_aj = preds[(mejor_ent["p_falta"], mejor_ent["vida_media"])]
    print(f"\nC) Prueba fuera de muestra en cortes {list(cortes[mitad:])} "
          f"(p_falta={mejor_ent['p_falta']}, vida_media={mejor_ent['vida_media']})")
    print(_tabla_calibracion(q_aj[pru], y[pru]))
    print(f"  Brier fuera de muestra: ingenuo {brier(p0, pru):.4f} → ajustado {brier(q_aj, pru):.4f}")

    final = grid.sort("brier_todo").row(0, named=True)  # versión final con todos los cortes
    q_final = preds[(final["p_falta"], final["vida_media"])]
    json.dump(dict(temporada=temporada, cortes=list(cortes), metas=len(casos),
                   p_falta=final["p_falta"], vida_media=final["vida_media"],
                   brier_ingenuo=round(brier(p0), 4), brier_ajustado=final["brier_todo"],
                   brier_ritmo=round(brier(ritmo), 4),
                   brier_tasa_base=round(brier(np.full_like(y, y.mean())), 4),
                   fuera_de_muestra=dict(cortes=list(cortes[mitad:]), ingenuo=round(brier(p0, pru), 4),
                                         ajustado=round(brier(q_aj, pru), 4)),
                   tabla_ingenuo=_tabla_calibracion(p0, y).to_dicts(),
                   tabla_ajustado=_tabla_calibracion(q_final, y).to_dicts()),
              open(archivo, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"\nPerillas finales: p_falta={final['p_falta']}, vida_media={final['vida_media']} "
          f"(Brier {brier(p0):.4f} → {final['brier_todo']:.4f})")
    print(f"Guardado {archivo}: el pronóstico normal lo usa automáticamente.")


if __name__ == "__main__":
    if "--backtest" in sys.argv:
        backtest()
    else:
        web = sys.argv[sys.argv.index("--web") + 1] if "--web" in sys.argv else None
        main(web)
