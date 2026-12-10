.PHONY: dev test eval docker-up docker-down

test:
	cd backend && pytest -v

eval:
	cd backend && python -c "import json; from app.eval.runner import run_evaluation_suite; print(json.dumps(run_evaluation_suite(), indent=2))"

docker-up:
	docker compose up --build

docker-down:
	docker compose down -v
