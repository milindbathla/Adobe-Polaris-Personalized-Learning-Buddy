# Local workflow (CLAUDE.md sections 3, 4 and 9). Without DATABASE_URL every target uses the local dev
# Postgres from the pgserver package (out/pgdata), so no Docker is needed.
PY ?= .venv/bin/python

.PHONY: db db-sync db-sync-dry migrate seed seed-dry workbooks workbooks-dry placement-build placement placement-dry courses courses-dry rubric rubric-dry careers-match careers careers-dry careers-embed goal-mapping goal-mapping-dry research research-dry research-embed nptel nptel-dry nptel-embed search-index search-embed concept-links nptel-topics nptel-approved reference reference-dry question-bank question-bank-dry minors minors-dry engine-courses engine-courses-dry topic-hours topic-hours-dry onboarding-index onboarding-api reset snapshot snapshot-status reseed test test-pg docker-build docker-up docker-down docker-logs docker-ps

db:        ## start (or reuse) the dev Postgres and print its DATABASE_URL
	$(PY) -m backend.app.db.devdb

db-sync:   ## copy all changes from Supabase (DATABASE_URL) into the local Postgres (LOCAL_DATABASE_URL)
	$(PY) -m db_access

db-sync-dry: ## preview changes on Supabase that are not in the local Postgres yet
	$(PY) -m db_access --dry-run

migrate:   ## apply pending migrations
	$(PY) -m backend.app.db.migrate

seed:      ## load the engine KB and the seed students (idempotent)
	$(PY) -m backend.app.seed.recommender

seed-dry:  ## show what a seed load would change, write nothing
	$(PY) -m backend.app.seed.recommender --dry-run

workbooks: ## ingest the goal-taxonomy workbooks (xls/; after `make seed`)
	$(PY) -m backend.app.ingest.load

workbooks-dry: ## show what a workbook ingest would change, write nothing
	$(PY) -m backend.app.ingest.load --dry-run

placement-build: ## regenerate data/seed/placement_insights/*.csv from data/raw/placement_insights.md
	$(PY) -m backend.app.ingest.placement build

placement: ## ingest the placement-insights partition (after `make seed`)
	$(PY) -m backend.app.ingest.placement load

placement-dry: ## show what a placement-insights ingest would change, write nothing
	$(PY) -m backend.app.ingest.placement load --dry-run
courses: ## ingest the course catalogue (2025 + 2026) and the course -> skill map from xls/course
	$(PY) -m backend.app.ingest.courses
courses-dry: ## show what a course ingest would change, write nothing
	$(PY) -m backend.app.ingest.courses --dry-run
rubric: ## ingest the course -> skill rubric map (204 skills, components, evidence; no weights)
	$(PY) -m backend.app.ingest.skill_rubric
rubric-dry: ## show what a rubric ingest would change, write nothing
	$(PY) -m backend.app.ingest.skill_rubric --dry-run
careers-match: ## regroup career titles with the LLM (LiteLLM) into data/seed/career_exploration/career_matches.json
	$(PY) -m backend.app.ingest.careers match
careers: ## ingest the career exploration map for onboarding (no model calls)
	$(PY) -m backend.app.ingest.careers load
careers-dry: ## show what a career exploration ingest would change, write nothing
	$(PY) -m backend.app.ingest.careers load --dry-run
careers-embed: ## embed new / changed career text through LiteLLM (EMBEDDING_MODEL, else the seed default)
	$(PY) -m backend.app.ingest.careers embed

goal-mapping: ## ingest the goal mapping (PoR / club / interest -> goal) for PoR suggestions; after workbooks, careers
	$(PY) -m backend.app.ingest.goal_mapping load
goal-mapping-dry: ## show what a goal-mapping ingest would change, write nothing
	$(PY) -m backend.app.ingest.goal_mapping load --dry-run

research: ## ingest the faculty research interest map (no model calls; exclusions in data/seed/research_map)
	$(PY) -m backend.app.ingest.research_map load
research-dry: ## show what a research-map ingest would change, write nothing
	$(PY) -m backend.app.ingest.research_map load --dry-run
research-embed: ## embed new / changed research-map text through LiteLLM (same model as careers-embed)
	$(PY) -m backend.app.ingest.research_map embed

nptel: ## ingest the NPTEL open-course catalogue: courses and lectures (no model calls; config in data/seed/nptel)
	$(PY) -m backend.app.ingest.nptel load
nptel-dry: ## show what an NPTEL ingest would change, write nothing
	$(PY) -m backend.app.ingest.nptel load --dry-run
nptel-embed: ## embed new / changed NPTEL course and lecture text through LiteLLM (same model as careers-embed)
	$(PY) -m backend.app.ingest.nptel embed

search-index: ## rebuild the chat entity index (kb.entity_search) from the retrieval views; make reset runs it
	$(PY) -m backend.app.ingest.search_index build

concept-links: ## rebuild the concept crosswalk (kb.concept_link); run after search-embed to add vector links
	$(PY) -m backend.app.ingest.concept_links build

search-embed: ## embed new / changed entity-index rows through LiteLLM (optional; resolution works without)
	$(PY) -m backend.app.ingest.search_index embed

nptel-approved: ## load the pre-approved MOOC / NPTEL course list (OE credit transfer); then make nptel-topics
	$(PY) -m backend.app.ingest.nptel_approved load

nptel-topics: ## link NPTEL lectures to engine-KB topics from stored vectors (after search-embed and nptel-embed)
	$(PY) -m backend.app.ingest.nptel_topics build

reference: ## load the global reference data: rulebook, offerings (no class times), academic calendar, exams (D35)
	$(PY) -m backend.app.ingest.reference load

reference-dry: ## show what a reference load would change, write nothing
	$(PY) -m backend.app.ingest.reference load --dry-run

question-bank: ## load the department question sheets (xls/question_bank) into kb.source_question; after `make courses`
	$(PY) -m backend.app.ingest.source_questions load

question-bank-dry: ## show what a question-bank load would change, write nothing
	$(PY) -m backend.app.ingest.source_questions load --dry-run

minors: ## load the active Minors (xls/minors) into kb.minor / minor_group / minor_course; after `make courses`
	$(PY) -m backend.app.ingest.minors load

minors-dry: ## show what a minors load would change, write nothing
	$(PY) -m backend.app.ingest.minors load --dry-run

engine-courses: ## every catalogue course and UG programme into the engine KB (D48); after courses, reference, minors
	$(PY) -m backend.app.ingest.engine_courses load

engine-courses-dry: ## show what an engine-courses load would change, write nothing
	$(PY) -m backend.app.ingest.engine_courses load --dry-run

topic-hours: ## fill study_hours of topics loaded before migration 0034 (credits split across the course's topics; D131)
	$(PY) -m backend.app.ingest.topic_hours load

topic-hours-dry: ## show what a topic-hours load would change, write nothing
	$(PY) -m backend.app.ingest.topic_hours load --dry-run

onboarding-index: ## onboarding similarity index (kb.concept / kb.concept_neighbor) from stored vectors; no model call. After the *-embed targets
	$(PY) -m onboarding index

onboarding-api: ## onboarding HTTP API on 127.0.0.1:8310 (no frontend yet)
	$(PY) -m onboarding serve

reset:     ## the local database (LOCAL_DATABASE_URL) back to the initial state, from the PINNED snapshot (D63; never rebuilt here): every student, memory and edit since is gone
	$(PY) -m backend.app.db.snapshot restore --yes

snapshot:  ## after ingesting new data: build a new initial-state snapshot and PIN it (make reset uses it from then on)
	$(PY) -m backend.app.db.snapshot build initial

snapshot-status: ## which snapshots exist on the local Postgres and whether they match the current inputs
	$(PY) -m backend.app.db.snapshot status

reseed:    ## rebuild DATABASE_URL from the seed files (drops it first; Supabase when .env points there)
	$(PY) -m backend.app.db.reset --yes

test:      ## selected suites (JSON reports stay local)
	$(PY) -m pytest backend/tests onboarding/tests orchestrator/tests agent_gateway/tests kb_builder/tests recommendation_system \
		"calander object/tests" -q

test-orch-pg: ## the orchestrator's suite with its memory on Postgres (D37)
	ORCH_TEST_STORE=pg $(PY) -m pytest orchestrator/tests -q

test-pg:   ## the recommender's own suite on Postgres
	REC_TEST_STORE=pg $(PY) -m pytest recommendation_system/tests -q

# The whole project in Docker (root Dockerfile, docker-compose.yml; D100). Stop the hand-started services first:
# the containers publish the same ports (3000, 4000, 8100, 8200) on 127.0.0.1.
docker-build: ## build every image (api, web, db-viewer)
	docker compose build

docker-up: ## start db, migrations, gateway, orchestrator, website and DB viewer in the background
	docker compose up -d --build

docker-down: ## stop the containers (the database volume and its data are kept)
	docker compose down

docker-logs: ## follow the logs of every service
	docker compose logs -f --tail=100

docker-ps: ## show each service and its health
	docker compose ps -a
