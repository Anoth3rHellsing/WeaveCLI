"""Barrera de las ramas de tareas."""

import unittest

from weave import barrera

RAMA = r"E:\proyectos\.weave-ramas\t3\mi-app"


class TestBarrera(unittest.TestCase):
    def test_bloqueados(self):
        for c in ["git push", "git push origin weave/t3", "cd x && git push -f", "git merge main",
                  "git rebase main", "git pull", "git checkout main", "git switch -c otra",
                  "git branch -D weave/t3", "git worktree remove x", "git remote add o url",
                  "git -C .. checkout main", "git cherry-pick abc", "GIT PUSH"]:
            with self.subTest(c=c):
                self.assertIsNotNone(barrera.motivo_bloqueo(c))

    def test_permitidos(self):
        for c in ["git status", "git diff", "git add -A", "git commit -m 'arreglo'", "git log --oneline",
                  "git checkout -- app.py", "git stash", "python -m unittest", "ls", "echo push",
                  "npm run merge-files", "git branch", ""]:
            with self.subTest(c=c):
                self.assertIsNone(barrera.motivo_bloqueo(c))

    def test_solo_en_ramas_de_tarea(self):
        self.assertIsNone(barrera.revisar("terminal", {"command": "git push"}, r"E:\Weave"))
        d = barrera.revisar("terminal", {"command": "git push"}, RAMA)
        self.assertEqual(d["action"], "block")
        self.assertIn("Bloqueado por Weave", d["message"])
        self.assertEqual(barrera.revisar("execute_code", {"code": "os.system('git push')"}, RAMA)["action"], "block")
        self.assertIsNone(barrera.revisar("read_file", {"path": "x"}, RAMA))
        self.assertIsNone(barrera.revisar("terminal", None, RAMA))
        self.assertTrue(barrera.es_rama_de_tarea("/home/x/.weave-ramas/t1/app"))
        self.assertFalse(barrera.es_rama_de_tarea("/home/x/no.weave-ramas/app"))


if __name__ == "__main__":
    unittest.main()
