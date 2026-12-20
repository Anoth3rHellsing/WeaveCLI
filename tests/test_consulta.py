"""Comando de consulta: días locales, tabla, saldo y cuadre (sin red)."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from weave import consulta, precios, registro

UTC_MENOS_5 = timezone(timedelta(hours=-5))


class TestConsulta(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_inicio_del_dia_local(self):
        ahora = datetime(2026, 11, 24, 21, 30, tzinfo=UTC_MENOS_5)
        self.assertEqual(consulta._iso(consulta.inicio_del_dia_local(0, ahora)),
                         "2026-11-24T05:00:00.000+00:00")
        self.assertEqual(consulta._iso(consulta.inicio_del_dia_local(1, ahora)),
                         "2026-11-23T05:00:00.000+00:00")

    def test_aviso_precios(self):
        d = precios.leer()
        self.assertIsNone(consulta.aviso_precios(d, date(2026, 12, 24)))  # 30 días
        self.assertIn("31 días", consulta.aviso_precios(d, date(2026, 12, 25)))

    def test_tabla_marca_estimacion_y_sin_precio(self):
        con = registro.conectar(":memory:")
        base = {"ts_utc": "2026-11-24T12:00:00", "clase_tarea": "x", "proveedor": "anthropic"}
        registro.insertar(con, dict(base, proyecto="weave", modelo="claude-opus-5-5",
                                    coste_usd=0.25, tokens_entrada=1000, tokens_salida=10,
                                    api_request_id="1"))
        registro.insertar(con, dict(base, proyecto="weave", modelo="raro", coste_usd=None,
                                    tokens_entrada=5, tokens_salida=1, api_request_id="2"))
        texto = consulta.tabla_gasto(registro.gasto(con, "2026-11-24"))
        self.assertIn("Total estimado: 0.2500 USD", texto)
        self.assertIn("sin precio", texto)
        self.assertIn("1 llamada(s) con un modelo que no está", texto)
        self.assertEqual(consulta.tabla_gasto([]), "Sin llamadas registradas en este periodo.")

    def test_informe_sombra(self):
        con = registro.conectar(":memory:")
        base = {"ts_utc": "2026-11-24T12:00:00", "proyecto": "p", "proveedor": "anthropic",
                "modelo": "claude-opus-5-5"}
        filas = [
            # mecánica: 2 llamadas en el mismo turno, la sombra ahorra 0.80
            dict(base, clase_tarea="mecanica", turno_id="t1", coste_usd=0.60, coste_sombra=0.10,
                 eleccion_sombra="deepseek-v4-pro/medium", api_request_id="1"),
            dict(base, clase_tarea="mecanica", turno_id="t1", coste_usd=0.40, coste_sombra=0.10,
                 eleccion_sombra="deepseek-v4-pro/medium", api_request_id="2"),
            # auxiliar: la sombra sale más cara
            dict(base, clase_tarea="auxiliar", turno_id="t2", coste_usd=0.01, coste_sombra=0.02,
                 eleccion_sombra="claude-haiku-5-5/low", api_request_id="3"),
            # sin clasificar: fuera del informe
            dict(base, clase_tarea="sin_clasificar", coste_usd=0.05, api_request_id="4"),
        ]
        for f in filas:
            registro.insertar(con, f)
        res = {r["clase_tarea"]: r for r in registro.sombra_por_clase(con, "2026-11-24")}
        self.assertEqual(set(res), {"mecanica", "auxiliar"})
        self.assertEqual((res["mecanica"]["tareas"], res["mecanica"]["llamadas"]), (1, 2))
        texto = consulta.tabla_sombra(list(res.values()), registro.sin_sombra(con, "2026-11-24"))
        # 0.79 / 1.01 = 78.2 %
        self.assertIn("La sombra habría ahorrado +0.7900 USD (+78.2% del real) en 2 tarea(s)", texto)
        self.assertIn("+0.8000", texto)  # ahorro de mecánica (real - sombra)
        self.assertIn("-0.0100", texto)  # auxiliar: la sombra sale más cara
        self.assertIn("COTA", texto)
        self.assertIn("Fuera del informe: 1 llamada(s)", texto)
        self.assertEqual(consulta.tabla_sombra([]), "Sin llamadas clasificadas en este periodo.")
        # excluir el único proyecto deja el informe vacío
        self.assertEqual(registro.sombra_por_clase(con, "2026-11-24", excluir=["p"]), [])
        self.assertEqual(registro.sin_sombra(con, "2026-11-24", excluir=["p"]), (0, 0))

    def test_texto_cuadre_saldo(self):
        t = consulta.texto_cuadre_saldo("2026-11-24T19:25:00", 5.87, 5.78, "USD", 0.0915, 22)
        self.assertIn("bajó 0.09 USD", t)
        self.assertIn("Diferencia: +0.0015 USD (+1.7%)", t)
        self.assertIn("2 decimales", t)
        recarga = consulta.texto_cuadre_saldo("2026-11-24T18:15:00", 0.87, 5.87, "USD", 0, 0)
        self.assertIn("subió 5.00 USD", recarga)
        self.assertIn("recarga", recarga)
        self.assertNotIn("bajó", recarga)
        cny = consulta.texto_cuadre_saldo("x", 10, 9, "CNY", 0.1, 1)
        self.assertIn("No lo comparo", cny)

    def test_leer_saldo(self):
        r = {"is_available": True, "balance_infos": [
            {"currency": "USD", "total_balance": "9.87", "granted_balance": "0.00",
             "topped_up_balance": "9.87"}]}
        self.assertEqual(consulta.leer_saldo(r), {"USD": 9.87})

    def test_clave_desde_env_de_hermes(self):
        env = self.dir / ".env"
        env.write_text("OTRA=1\nDEEPSEEK_API_KEY=sk-prueba\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DEEPSEEK_API_KEY", None)
            self.assertEqual(consulta.clave_deepseek(env), "sk-prueba")
            self.assertIsNone(consulta.clave_deepseek(self.dir / "no-existe"))

    def test_cuadre_contra_state_db(self):
        state = self.dir / "state.db"
        h = sqlite3.connect(state)
        h.execute("CREATE TABLE sessions (id TEXT, estimated_cost_usd REAL, api_call_count INT)")
        h.executemany("INSERT INTO sessions VALUES (?, ?, ?)",
                      [("s1", 0.0017415, 1), ("s2", 0.5, 3)])
        h.commit()
        h.close()
        con = registro.conectar(":memory:")
        base = {"ts_utc": "2026-11-24T12:00:00", "clase_tarea": "x", "proveedor": "deepseek",
                "modelo": "deepseek-flash", "proyecto": "p"}
        registro.insertar(con, dict(base, sesion_id="s1", coste_usd=0.0017415, api_request_id="a"))
        registro.insertar(con, dict(base, sesion_id="s2", coste_usd=0.1, api_request_id="b"))
        res = {r["sesion_id"]: r for r in consulta.cuadre(con, state, "2026-11-24")}
        self.assertAlmostEqual(res["s1"]["weave"], res["s1"]["hermes"])
        self.assertEqual(res["s2"]["llamadas_hermes"], 3)


if __name__ == "__main__":
    unittest.main()
