-- demo-seed-v2.sql  —  Idempotent rich demo data for local/development environments.
-- NEVER runs when QEVN_ENV=production.

DO $seed$
DECLARE
  v_org  uuid := 'f052287c-4edc-4ee4-82c5-88e3423c99b2';

  -- Users
  v_admin uuid := 'd52a811d-84ed-47b2-8430-977d648f0c74';
  v_neha  uuid := '27841345-98ee-4eb2-82a0-b4a5ef5dcb17';
  v_arjun uuid := '8b8bd43e-5a83-44c8-9d19-99e349b7b19d';
  v_rohan uuid := '6e7c7756-5c2d-4b49-bd81-15c5fdc683b0';
  v_maya  uuid := '4688c5c3-bf91-408e-98e2-759fd4a4783d';

  -- KPIs
  v_kpi_research      uuid := '50a1a9b2-8982-4d68-9208-dcc52d0f3e0c';
  v_kpi_milestones    uuid := '82496dea-28df-4131-944d-35d2f04dc48b';
  v_kpi_pr_turnaround uuid := '67eedbed-b9f3-4ee1-ad7f-18c3bebbc885';
  v_kpi_acceptance    uuid := 'e62e2f39-6cfc-4f16-9bcc-2a56f0d610ce';

  -- Cycle & template
  v_cycle   uuid := 'c18163de-279f-4911-98a2-6b373ca97307';
  v_tmpl_v  uuid := 'e891d89f-5861-42a2-99b4-74f52221c261';

  -- Projects
  v_proj_qevn uuid := '90309489-f980-43c9-b4de-eb365fb17b28';
  v_proj_ops  uuid := '8d40ca94-1b80-4fe8-88b1-44105cee7a2a';

  -- Tasks
  v_task1 uuid := 'a49302bb-a2e1-4e9a-a4f0-40ae270cdc8d';
  v_task2 uuid := 'c0c1b3b7-0b86-4692-8a9d-9021552e8f08';
  v_task3 uuid := '77a8fa71-87dd-4cdc-b097-005382af929a';

  v_cka_neha_research    uuid;
  v_cka_arjun_milestones uuid;
  v_cka_rohan_pr         uuid;
  v_cka_neha_acceptance  uuid;

  today date := CURRENT_DATE;

BEGIN

  -- ── 1. Update Google OAuth users ──────────────────────────────────────────────
  UPDATE users SET name='Shlok Mishra', role_title='Full Stack Developer', onboarding_completed=TRUE, profile_completed_at=created_at
   WHERE email='shlokmishra8788@gmail.com' AND (name=email OR name='shlokmishra8788@gmail.com');

  UPDATE users SET name='Shlok (Work)', role_title='Engineering Lead', onboarding_completed=TRUE, profile_completed_at=created_at
   WHERE email='shlokmishrawork@gmail.com' AND (name=email OR name='shlokmishrawork@gmail.com');

  -- ── 2. User bios / skills ─────────────────────────────────────────────────────
  UPDATE users SET bio='Frontend Intern specialising in React and design systems.', skills=ARRAY['React','TypeScript','CSS','Figma']
   WHERE id=v_neha AND (bio IS NULL OR bio='');
  UPDATE users SET bio='Backend Intern focused on FastAPI, PostgreSQL and async systems.', skills=ARRAY['Python','FastAPI','PostgreSQL','Redis']
   WHERE id=v_arjun AND (bio IS NULL OR bio='');
  UPDATE users SET bio='Backend Intern learning distributed systems and worker queues.', skills=ARRAY['Python','Docker','GitHub Actions','SQL']
   WHERE id=v_rohan AND (bio IS NULL OR bio='');
  UPDATE users SET bio='Product Analyst driving KPI frameworks and data-backed decisions.', skills=ARRAY['SQL','Analytics','Notion','Excel']
   WHERE id=v_maya AND (bio IS NULL OR bio='');

  -- ── 3. KPI assignments for interns ───────────────────────────────────────────
  INSERT INTO cycle_kpi_assignments(id,cycle_id,user_id,kpi_id,template_version_id,effective_from,target,target_level,kpi_snapshot)
  SELECT gen_random_uuid(), v_cycle, v.uid, k.id, v_tmpl_v, today-60, v.tgt, v.lvl,
         jsonb_build_object(
           'kpi_name', k.name, 'kra_id', k.kra_id, 'kra_name', kr.name, 'kra_weight', kr.weight,
           'direction', k.direction, 'aggregation', k.aggregation, 'metric_type', k.metric_type,
           'cadence', k.cadence, 'unit', k.unit, 'weight', k.weight, 'kw', k.weight, 'target', v.tgt
         )
  FROM (VALUES
    (v_neha,  v_kpi_research,      5::numeric,  'standard'),
    (v_arjun, v_kpi_milestones,    8::numeric,  'standard'),
    (v_rohan, v_kpi_pr_turnaround, 48::numeric, 'standard'),
    (v_neha,  v_kpi_acceptance,    90::numeric, 'stretch')
  ) AS v(uid, kid, tgt, lvl)
  JOIN kpis k ON k.id = v.kid
  JOIN kras kr ON kr.id = k.kra_id
  ON CONFLICT (cycle_id,user_id,kpi_id,revision) DO NOTHING;

  SELECT id INTO v_cka_neha_research    FROM cycle_kpi_assignments WHERE cycle_id=v_cycle AND user_id=v_neha  AND kpi_id=v_kpi_research    LIMIT 1;
  SELECT id INTO v_cka_arjun_milestones FROM cycle_kpi_assignments WHERE cycle_id=v_cycle AND user_id=v_arjun AND kpi_id=v_kpi_milestones  LIMIT 1;
  SELECT id INTO v_cka_rohan_pr         FROM cycle_kpi_assignments WHERE cycle_id=v_cycle AND user_id=v_rohan AND kpi_id=v_kpi_pr_turnaround LIMIT 1;
  SELECT id INTO v_cka_neha_acceptance  FROM cycle_kpi_assignments WHERE cycle_id=v_cycle AND user_id=v_neha  AND kpi_id=v_kpi_acceptance   LIMIT 1;

  -- ── 4. KPI actuals ───────────────────────────────────────────────────────────
  -- kpi_actuals columns: assignment_id, value, source, entered_by + optional denominator, evidence, approved_by/at
  IF v_cka_neha_research IS NOT NULL THEN
    INSERT INTO kpi_actuals(assignment_id,value,source,entered_by)
    VALUES(v_cka_neha_research,3,'self_report',v_neha) ON CONFLICT DO NOTHING;
  END IF;
  IF v_cka_arjun_milestones IS NOT NULL THEN
    INSERT INTO kpi_actuals(assignment_id,value,source,entered_by)
    VALUES(v_cka_arjun_milestones,5,'self_report',v_arjun) ON CONFLICT DO NOTHING;
  END IF;
  IF v_cka_rohan_pr IS NOT NULL THEN
    INSERT INTO kpi_actuals(assignment_id,value,source,entered_by)
    VALUES(v_cka_rohan_pr,36,'self_report',v_rohan) ON CONFLICT DO NOTHING;
  END IF;

  -- ── 5. KPI forecasts ─────────────────────────────────────────────────────────
  -- kpi_forecasts columns: kpi_assignment_id, cycle_id, elapsed_fraction, working_days_elapsed,
  --   working_days_total, actual_to_date, projected_actual, raw_projected_attainment,
  --   projected_attainment, status, confidence, calc_version, explanation, phasing_curve
  IF v_cka_neha_research IS NOT NULL THEN
    INSERT INTO kpi_forecasts(kpi_assignment_id,cycle_id,elapsed_fraction,working_days_elapsed,working_days_total,
                              actual_to_date,projected_actual,raw_projected_attainment,projected_attainment,
                              status,confidence,calc_version,explanation)
    VALUES(v_cka_neha_research,v_cycle,0.5,30,60,3,4.2,0.84,0.84,'at_risk','medium','v2',
           '{"note":"On track for 3–4 validated findings by cycle end based on current pace."}'::jsonb)
    ON CONFLICT (kpi_assignment_id,calc_version) DO NOTHING;
  END IF;
  IF v_cka_arjun_milestones IS NOT NULL THEN
    INSERT INTO kpi_forecasts(kpi_assignment_id,cycle_id,elapsed_fraction,working_days_elapsed,working_days_total,
                              actual_to_date,projected_actual,raw_projected_attainment,projected_attainment,
                              status,confidence,calc_version,explanation)
    VALUES(v_cka_arjun_milestones,v_cycle,0.5,30,60,5,8.5,1.06,1.00,'on_track','high','v2',
           '{"note":"Strong momentum — 5 of 8 milestones delivered with 30 days remaining."}'::jsonb)
    ON CONFLICT (kpi_assignment_id,calc_version) DO NOTHING;
  END IF;
  IF v_cka_rohan_pr IS NOT NULL THEN
    INSERT INTO kpi_forecasts(kpi_assignment_id,cycle_id,elapsed_fraction,working_days_elapsed,working_days_total,
                              actual_to_date,projected_actual,raw_projected_attainment,projected_attainment,
                              status,confidence,calc_version,explanation)
    VALUES(v_cka_rohan_pr,v_cycle,0.5,30,60,36,34,1.18,1.00,'on_track','high','v2',
           '{"note":"PR turnaround averaging 36h, well below the 48h target."}'::jsonb)
    ON CONFLICT (kpi_assignment_id,calc_version) DO NOTHING;
  END IF;
  IF v_cka_neha_acceptance IS NOT NULL THEN
    INSERT INTO kpi_forecasts(kpi_assignment_id,cycle_id,elapsed_fraction,working_days_elapsed,working_days_total,
                              actual_to_date,projected_actual,raw_projected_attainment,projected_attainment,
                              status,confidence,calc_version,explanation)
    VALUES(v_cka_neha_acceptance,v_cycle,0.5,30,60,NULL,78,0.87,0.87,'at_risk','low','v2',
           '{"note":"2 of last 5 submissions required revisions. Checklist quality review recommended."}'::jsonb)
    ON CONFLICT (kpi_assignment_id,calc_version) DO NOTHING;
  END IF;

  -- ── 6. EOD updates ───────────────────────────────────────────────────────────
  INSERT INTO eod_updates(user_id,workday,body) VALUES
    (v_neha, today-1,'{"done":["Completed review flow wireframes","Added acceptance item validation to TaskForm"],"next":["Wire up API calls in TasksView"],"blockers":[]}'::jsonb),
    (v_arjun,today-1,'{"done":["Fixed pagination bug in /tasks?scope=team","Added PR-to-task commit linking"],"next":["Write tests for GitHub webhook handler"],"blockers":["Waiting on admin token for private repo tests"]}'::jsonb),
    (v_rohan,today-1,'{"done":["Deployed Redis rate limiter middleware","Wrote migration 008"],"next":["Add pgvector HNSW index after image upgrade"],"blockers":[]}'::jsonb),
    (v_neha, today-2,'{"done":["Styled attendance corrections table","Fixed mobile layout on 390px"],"next":["Add transfer banner to DashboardView"],"blockers":[]}'::jsonb),
    (v_arjun,today-2,'{"done":["Implemented connect-repo preview endpoint","Added contributors/languages to sync return"],"next":["Seed demo KPI assignments"],"blockers":[]}'::jsonb),
    (v_admin,today-1,'{"done":["Reviewed 3 task submissions","Approved Neha attendance correction","Set Q4 KPI targets for all interns"],"next":["Review Arjun PR on GitHub analytics"],"blockers":[]}'::jsonb)
  ON CONFLICT (user_id,workday) DO NOTHING;

  -- ── 7. Check-ins ─────────────────────────────────────────────────────────────
  INSERT INTO check_ins(org_id,subject_user_id,manager_id,cadence,scheduled_for,notes,action_items) VALUES
    (v_org,v_neha, v_admin,'weekly', today-7, 'Good progress on UI polish. Focus on wiring up API calls this week.','[{"text":"Complete task evidence upload flow","done":false}]'::jsonb),
    (v_org,v_arjun,v_admin,'weekly', today-7, 'Excellent backend work. Add integration tests before merging.','[{"text":"Write GitHub webhook HMAC test","done":true},{"text":"Add preview-repo unit test","done":false}]'::jsonb),
    (v_org,v_rohan,v_admin,'weekly', today-14,'Rate limiter working well. Next: add metrics dashboard widget.','[{"text":"Expose /metrics via Prometheus","done":true}]'::jsonb),
    (v_org,v_neha, v_admin,'weekly', today,   'Reviewed acceptance rate KPI — needs attention.','[{"text":"Review last 5 rejected submissions with Admin","done":false}]'::jsonb)
  ON CONFLICT DO NOTHING;

  -- ── 8. Manager notes ─────────────────────────────────────────────────────────
  INSERT INTO manager_notes(subject_user_id,author_id,body) VALUES
    (v_neha, v_admin,'Strong communication and design instincts. Needs to build confidence in backend integration.'),
    (v_arjun,v_admin,'Outstanding technical depth for an intern. Ready for a lead intern task next sprint.'),
    (v_rohan,v_admin,'Consistent, reliable delivery. Would benefit from more visible proactive communication.'),
    (v_maya, v_admin,'Sharp analytical thinking. Driving KPI framework adoption across the team effectively.')
  ON CONFLICT DO NOTHING;

  -- ── 9. Shared feedback ───────────────────────────────────────────────────────
  INSERT INTO shared_feedback(subject_user_id,author_id,body,cycle_id) VALUES
    (v_neha, v_admin,'Neha''s attention to UX detail is exceptional. The transfer-banner implementation was clean and proactive.',v_cycle),
    (v_arjun,v_neha, 'Arjun unblocked me twice this week by reviewing my API contracts before I started the frontend integration.',v_cycle),
    (v_rohan,v_arjun,'Rohan''s migration runner is solid. Saved hours of manual psql work during the upgrade.',v_cycle),
    (v_maya, v_admin,'Maya''s KPI target analysis for Q4 was thorough and helped the entire team align on realistic stretch goals.',v_cycle)
  ON CONFLICT DO NOTHING;

  -- ── 10. Blocker escalations ───────────────────────────────────────────────────
  INSERT INTO blocker_escalations(task_id,raised_by,category,description,dependency_owner_id) VALUES
    (v_task2,v_arjun,'external_dependency','Need Admin-level GitHub OAuth token to test private repo sync end-to-end.',v_admin),
    (v_task1,v_neha, 'technical','API /reports/scorecard returns null overall_score when no kpi_actuals exist — needs backend fix.',v_admin)
  ON CONFLICT DO NOTHING;

  -- ── 11. Leave intervals ───────────────────────────────────────────────────────
  INSERT INTO leave_intervals(user_id,start_day,end_day,half_day,status,approved_by) VALUES
    (v_neha, today+14,today+16,false,'approved',v_admin),
    (v_arjun,today+7, today+7, true, 'pending', NULL),
    (v_rohan,today-10,today-10,false,'approved',v_admin)
  ON CONFLICT DO NOTHING;

  -- ── 12. GitHub activity ────────────────────────────────────────────────────────
  INSERT INTO project_git_activities(project_id,org_id,event_type,external_id,sha,title,author_login,author_name,user_id,branch,html_url,state,commits_count,additions,deletions,files_changed,changed_files,occurred_at)
  VALUES
    (v_proj_qevn,v_org,'commit','sha-neha-001','a1b2c3d','feat: add attendance corrections/mine endpoint','neha-dev','Neha Verma',v_neha,'main','https://github.com/octocat/Hello-World/commit/a1b2c3d',NULL,1,85,12,3,'["backend/app/api/attendance.py","frontend/app/components/views/AttendanceView.tsx","db/migrations/007_saas_billing_invites_assistant.sql"]'::jsonb,now()-interval'2 days'),
    (v_proj_qevn,v_org,'commit','sha-arjun-001','b2c3d4e','feat: preview-repo endpoint with live GitHub validation','arjun-dev','Arjun Demo',v_arjun,'main','https://github.com/octocat/Hello-World/commit/b2c3d4e',NULL,1,142,8,5,'["backend/app/api/github.py","backend/app/services/github_sync.py","backend/tests/test_github.py","frontend/app/components/views/DashboardView.tsx","scripts/demo-seed-v2.sql"]'::jsonb,now()-interval'1 day'),
    (v_proj_qevn,v_org,'commit','sha-rohan-001','c3d4e5f','feat: Redis rate limiter + pgvector migration 008','rohan-dev','Rohan Mehta',v_rohan,'main','https://github.com/octocat/Hello-World/commit/c3d4e5f',NULL,1,198,25,6,'["backend/app/middleware.py","backend/app/services/metrics.py","db/migrations/008_rag_and_onboarding.sql","docker-compose.yml","scripts/seed-demo-passwords.py","Caddyfile"]'::jsonb,now()-interval'3 hours'),
    (v_proj_qevn,v_org,'pull_request','pr-arjun-001',NULL,'GitHub OAuth PKCE + encrypted token storage','arjun-dev','Arjun Demo',v_arjun,'feature/github-oauth','https://github.com/octocat/Hello-World/pull/42','open',3,310,45,8,'[]'::jsonb,now()-interval'6 hours'),
    (v_proj_qevn,v_org,'commit','sha-neha-002','d4e5f6a','fix: transfer banner shows proactively on cross-device session','neha-dev','Neha Verma',v_neha,'main','https://github.com/octocat/Hello-World/commit/d4e5f6a',NULL,1,44,6,2,'["frontend/app/components/views/DashboardView.tsx","frontend/app/components/views/AttendanceView.tsx"]'::jsonb,now()-interval'1 day 4 hours'),
    (v_proj_qevn,v_org,'pull_request','pr-neha-001',NULL,'Profile onboarding wizard — multi-step setup flow','neha-dev','Neha Verma',v_neha,'feature/onboarding-wizard','https://github.com/octocat/Hello-World/pull/43','merged',5,480,12,11,'[]'::jsonb,now()-interval'4 hours')
  ON CONFLICT (project_id,event_type,external_id) DO NOTHING;

  -- ── 13. Task evidence ─────────────────────────────────────────────────────────
  -- No unique constraint on task_evidence — check first
  IF NOT EXISTS (SELECT 1 FROM task_evidence WHERE task_id=v_task1 AND url='https://loom.com/share/demo-insight-brief') THEN
    INSERT INTO task_evidence(task_id,kind,note,url,added_by)
    VALUES(v_task1,'link','Loom walkthrough of customer insight brief','https://loom.com/share/demo-insight-brief',v_neha);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM task_evidence WHERE task_id=v_task2 AND url='https://github.com/octocat/Hello-World/pull/42') THEN
    INSERT INTO task_evidence(task_id,kind,note,url,added_by)
    VALUES(v_task2,'link','GitHub PR with commit analytics widget implementation','https://github.com/octocat/Hello-World/pull/42',v_arjun);
  END IF;

  -- ── 14. Task review for completed task ────────────────────────────────────────
  IF NOT EXISTS (SELECT 1 FROM task_reviews WHERE task_id=v_task3 AND reviewer_id=v_admin) THEN
    INSERT INTO task_reviews(task_id,reviewer_id,decision,rating,comment)
    VALUES(v_task3,v_admin,'accepted',4,'Thorough checklist coverage. Minor: add a screenshot of the final sprint board.');
  END IF;

  RAISE NOTICE 'demo-seed-v2 complete';

END $seed$;
