.PHONY: install run test lint docker sample eval index deploy destroy

install:
	pip install -r requirements-dev.txt -r requirements-ml.txt

run:
	uvicorn app.main:app --reload

test:
	pytest -q

lint:
	ruff check .

docker:
	docker compose up --build

sample:
	python scripts/send_webhook.py --all

eval:
	python eval/run_eval.py --mode heuristic
	python eval/run_eval.py --mode knn

index:
	python scripts/index_tickets.py

# AWS (costs money while it is up, see README)
deploy:
	sam build && sam deploy --guided --stack-name ticket-triage --capabilities CAPABILITY_IAM

destroy:
	sam delete --stack-name ticket-triage
