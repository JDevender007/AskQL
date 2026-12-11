.PHONY: test demo eval serve docker
test:      ; python -m pytest -q
demo:      ; python -m askql init-demo
eval: demo ; python -m askql eval evals/demo_cases.json --min-accuracy 0.9
serve:     ; python -m askql serve
docker:    ; docker compose up --build
