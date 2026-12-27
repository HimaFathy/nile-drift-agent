.PHONY: coverage test harness verify clean

test:
	python3 -m pytest -q

harness:
	PYTHONPATH=src python3 scripts/run_harness.py

# Re-run the harness and fail if the agent ever reports success on a wrong table.
verify: harness
	@python3 -c "import json,sys; d=json.load(open('evidence/harness.json')); \
	a=[s for s in d['systems'] if s['system']=='repair-agent'][0]; \
	print('success_while_wrong =', a['wrong']); sys.exit(1 if a['wrong'] else 0)"

clean:
	rm -rf .pytest_cache src/*.egg-info

coverage:
	PYTHONPATH=src python3 scripts/coverage.py
