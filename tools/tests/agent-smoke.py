"""Run the actual agent on synthetic files, never Mia accounts/databases.

On PS5 with the new server sources on PYTHONPATH and its existing Python environment:
python agent-smoke.py /tmp/a-new-empty-directory
Reads the inference key only on that host. No service or preset changes.
"""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from mia.agent_store import AgentStore
from mia.agent_runner import AgentRunner
from mia.agent_tools import browser_checks
from mia.family import Model
from mia.llm import Slot
from mia.router import RouterBackend

root = Path(sys.argv[1]).resolve()
if root.exists() and any(root.iterdir()):
    raise RuntimeError("the synthetic test directory must be new and empty")
store = AgentStore(root)
state = SimpleNamespace(agent_store=store, tasks=set(), slot=Slot(),
    store=SimpleNamespace(user_by_id=lambda id: {"active": True}),
    backend=RouterBackend("http://127.0.0.1:8080", "http://127.0.0.1:8081",
                          Path("/srv/llm/api-key").read_text().strip()))
runner = AgentRunner(state)
model = Model("mao", "Gemma 12B", "gemma-4-12b-xl", context=98304)


async def main():
    p = store.create("synthetic-test", "planificateur de test")
    prompts = [
        "Crée un joli petit planificateur de tâches responsive, en français, HTML/CSS/JS autonome. "
        "Un champ #task-title et un bouton #add-task ajoutent des tâches dans #tasks. Chaque tâche a une "
        "case à cocher et peut être supprimée. #remaining indique le nombre de tâches non terminées. "
        "Boutons de filtre data-filter=all, open, done. Persiste dans localStorage et résiste au JSON "
        "corrompu. Pas de tâches préremplies. Vérifie ajout, case cochée, filtre et rechargement avec run_checks.",
        "Ajoute un bouton #theme-toggle pour alterner clair et sombre, persistant après rechargement, "
        "sans casser les tâches ni les filtres. Vérifie les fonctions préexistantes et ce bouton.",
    ]
    results = []
    for prompt in prompts:
        job = store.start("synthetic-test", p["id"], prompt, model.id, "balanced")
        task = asyncio.create_task(runner.run(job, "synthetic-test", model))
        last = None
        while not task.done():
            value = store.job(job["id"])
            progress = (value["state"], value["events"][-1]["name"] if value["events"] else "")
            if progress != last:
                print(json.dumps({"job": job["id"], "progress": progress}), flush=True)
                last = progress
            await asyncio.sleep(2)
        await task
        final = store.job(job["id"])
        results.append({"id": job["id"], "state": final["state"], "usage": final["usage"], "error": final["error"]})
        print(json.dumps(results[-1]), flush=True)
        if final["state"] != "done":
            break
    # Independent acceptance checks, not the tests chosen by the model.
    checks = await browser_checks(store.work(p["id"]), [
        {"action": "fill", "selector": "#task-title", "value": "Vérifier le projet"},
        {"action": "click", "selector": "#add-task"},
        {"action": "expect_text", "selector": "#tasks", "value": "Vérifier le projet"},
        {"action": "expect_text", "selector": "#remaining", "value": "1"},
        {"action": "click", "selector": "#tasks input[type=checkbox]"},
        {"action": "expect_text", "selector": "#remaining", "value": "0"},
        {"action": "click", "selector": "[data-filter=open]"},
        {"action": "expect_count", "selector": "#tasks input[type=checkbox]:visible", "value": "0"},
        {"action": "click", "selector": "[data-filter=done]"},
        {"action": "expect_visible", "selector": "#tasks input[type=checkbox]"},
        {"action": "reload"},
        {"action": "expect_text", "selector": "#tasks", "value": "Vérifier le projet"},
    ])
    (root/"smoke-report.json").write_text(json.dumps({"jobs": results, "independent_checks": checks}, indent=2))
    print(json.dumps({"independent_checks": checks}), flush=True)


asyncio.run(main())
