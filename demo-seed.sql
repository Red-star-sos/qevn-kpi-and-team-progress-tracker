-- Fictional, repeatable local demo content for the existing QEVN Local tenant.
-- Apply with: Get-Content -Raw .\demo-seed.sql | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U qevn -d qevn
BEGIN;
DO $$
DECLARE
  o uuid;
  admin_id uuid;
  v_dept_id uuid;
  v_team_id uuid;
  maya_id uuid;
  arjun_id uuid;
  neha_id uuid;
  rohan_id uuid;
  v_template_id uuid;
  version_id uuid;
  v_kra_id uuid;
  v_kpi_id uuid;
  eng_tpl_id uuid;
  eng_ver_id uuid;
  eng_kra1_id uuid;
  eng_kra2_id uuid;
  eng_kpi1_id uuid;
  eng_kpi2_id uuid;
  eng_kpi3_id uuid;
  v_cycle_id uuid;
  v_assignment_id uuid;
  task_id uuid;
  r_hr uuid;
  r_mgr uuid;
  r_lead uuid;
  r_rev uuid;
  r_emp uuid;
  r_aud uuid;
  t_base timestamptz;
BEGIN
  SELECT id INTO o FROM organizations WHERE name='QEVN Local' ORDER BY created_at LIMIT 1;
  IF o IS NULL THEN RAISE EXCEPTION 'QEVN Local organization is missing'; END IF;
  SELECT id INTO admin_id FROM users WHERE org_id=o ORDER BY created_at LIMIT 1;

  -- Starter system roles (PRD §3.1)
  INSERT INTO roles(org_id,key,name,description,is_system,is_super_admin)
  VALUES
    (o,'hr_admin','HR / Operations Admin','People records, teams, work calendars, attendance policies, correction approvals and operational reports.',true,false),
    (o,'manager','Department / Team Manager','Create cycles, assign goals and tasks, review work, approve team attendance corrections and view team performance.',true,false),
    (o,'team_lead','Team Lead / Mentor','Daily task allocation, blocker removal, evidence review and feedback.',true,false),
    (o,'reviewer','Reviewer / Approver','Review submitted work, accept / request changes, rate quality where authorized.',true,false),
    (o,'employee','Employee / Intern','View personal responsibilities, work on assigned tasks, submit outcomes, use attendance timer and view own reports.',true,false),
    (o,'auditor','Auditor / Read Only','Inspect permitted records and audit events without editing.',true,false)
  ON CONFLICT (org_id, key, version) DO NOTHING;

  SELECT id INTO r_hr FROM roles WHERE org_id=o AND key='hr_admin' AND version=1;
  SELECT id INTO r_mgr FROM roles WHERE org_id=o AND key='manager' AND version=1;
  SELECT id INTO r_lead FROM roles WHERE org_id=o AND key='team_lead' AND version=1;
  SELECT id INTO r_rev FROM roles WHERE org_id=o AND key='reviewer' AND version=1;
  SELECT id INTO r_emp FROM roles WHERE org_id=o AND key='employee' AND version=1;
  SELECT id INTO r_aud FROM roles WHERE org_id=o AND key='auditor' AND version=1;

  -- HR Admin grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_hr,'org','view','org_wide'),(r_hr,'org','create','org_wide'),(r_hr,'org','edit','org_wide'),(r_hr,'org','delete','org_wide'),
    (r_hr,'roles','view','org_wide'),(r_hr,'roles','assign','org_wide'),
    (r_hr,'cycles','view','org_wide'),(r_hr,'goals','view','org_wide'),(r_hr,'tasks','view','org_wide'),
    (r_hr,'attendance','view','org_wide'),(r_hr,'attendance','create','org_wide'),(r_hr,'attendance','edit','org_wide'),(r_hr,'attendance','approve','org_wide'),(r_hr,'attendance','export','org_wide'),
    (r_hr,'reports','view','org_wide'),(r_hr,'reports','export','org_wide')
  ON CONFLICT DO NOTHING;

  -- Manager grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_mgr,'org','view','department'),(r_mgr,'org','view','team'),
    (r_mgr,'cycles','view','org_wide'),
    (r_mgr,'goals','view','department'),(r_mgr,'goals','view','team'),(r_mgr,'goals','edit','department'),(r_mgr,'goals','edit','team'),(r_mgr,'goals','approve','department'),(r_mgr,'goals','approve','team'),
    (r_mgr,'tasks','view','department'),(r_mgr,'tasks','view','team'),(r_mgr,'tasks','create','department'),(r_mgr,'tasks','create','team'),(r_mgr,'tasks','edit','department'),(r_mgr,'tasks','edit','team'),(r_mgr,'tasks','assign','department'),(r_mgr,'tasks','assign','team'),(r_mgr,'tasks','approve','department'),(r_mgr,'tasks','approve','team'),
    (r_mgr,'attendance','view','department'),(r_mgr,'attendance','view','team'),(r_mgr,'attendance','create','self'),(r_mgr,'attendance','approve','department'),(r_mgr,'attendance','approve','team'),
    (r_mgr,'reports','view','department'),(r_mgr,'reports','view','team'),(r_mgr,'reports','export','department'),(r_mgr,'reports','export','team')
  ON CONFLICT DO NOTHING;

  -- Team Lead grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_lead,'org','view','team'),(r_lead,'org','view','direct_reports'),
    (r_lead,'cycles','view','org_wide'),
    (r_lead,'goals','view','team'),(r_lead,'goals','view','direct_reports'),(r_lead,'goals','edit','self'),(r_lead,'goals','approve','direct_reports'),
    (r_lead,'tasks','view','team'),(r_lead,'tasks','view','direct_reports'),(r_lead,'tasks','create','team'),(r_lead,'tasks','edit','team'),(r_lead,'tasks','assign','team'),(r_lead,'tasks','assign','direct_reports'),(r_lead,'tasks','approve','team'),(r_lead,'tasks','approve','direct_reports'),
    (r_lead,'attendance','view','team'),(r_lead,'attendance','view','direct_reports'),(r_lead,'attendance','create','self'),(r_lead,'attendance','approve','direct_reports'),
    (r_lead,'reports','view','team'),(r_lead,'reports','view','direct_reports')
  ON CONFLICT DO NOTHING;

  -- Reviewer grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_rev,'org','view','self'),
    (r_rev,'cycles','view','org_wide'),
    (r_rev,'goals','view','assigned'),(r_rev,'goals','view','self'),(r_rev,'goals','approve','assigned'),
    (r_rev,'tasks','view','assigned'),(r_rev,'tasks','edit','assigned'),(r_rev,'tasks','approve','assigned'),
    (r_rev,'attendance','view','self'),(r_rev,'attendance','create','self'),
    (r_rev,'reports','view','assigned'),(r_rev,'reports','view','self')
  ON CONFLICT DO NOTHING;

  -- Employee / Intern grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_emp,'org','view','self'),
    (r_emp,'cycles','view','org_wide'),
    (r_emp,'goals','view','self'),(r_emp,'goals','edit','self'),
    (r_emp,'tasks','view','assigned'),(r_emp,'tasks','view','self'),(r_emp,'tasks','create','self'),(r_emp,'tasks','edit','assigned'),(r_emp,'tasks','edit','self'),(r_emp,'tasks','assign','self'),
    (r_emp,'attendance','view','self'),(r_emp,'attendance','create','self'),
    (r_emp,'reports','view','self'),(r_emp,'reports','export','self')
  ON CONFLICT DO NOTHING;

  -- Auditor grants
  INSERT INTO role_permissions(role_id,module,action,scope) VALUES
    (r_aud,'org','view','org_wide'),(r_aud,'roles','view','org_wide'),(r_aud,'cycles','view','org_wide'),
    (r_aud,'goals','view','org_wide'),(r_aud,'tasks','view','org_wide'),(r_aud,'attendance','view','org_wide'),
    (r_aud,'reports','view','org_wide'),(r_aud,'audit','view','org_wide')
  ON CONFLICT DO NOTHING;

  INSERT INTO departments(org_id,name) VALUES(o,'Demo Operations')
    ON CONFLICT(org_id,name) DO UPDATE SET status='active' RETURNING id INTO v_dept_id;
  INSERT INTO teams(org_id,department_id,name,manager_id) VALUES(o,v_dept_id,'Demo Delivery',admin_id)
    ON CONFLICT(department_id,name) DO UPDATE SET status='active' RETURNING id INTO v_team_id;

  INSERT INTO users(org_id,auth_subject,email,name,employee_code,employment_type,role_title,department_id,team_id,manager_id,timezone,status,start_date,github_username,github_profile_url,github_connected_at)
    VALUES(o,'qevn-demo-maya','maya.demo@qevn.local','Maya Demo','DEMO-001','employee','Product Analyst',v_dept_id,v_team_id,admin_id,'Asia/Kolkata','active',DATE '2026-01-05','maya-ops','https://github.com/maya-ops',now())
    ON CONFLICT(auth_subject) DO UPDATE SET name=EXCLUDED.name,employment_type=EXCLUDED.employment_type,role_title=EXCLUDED.role_title,status='active',department_id=v_dept_id,team_id=v_team_id,manager_id=admin_id,github_username=COALESCE(users.github_username,EXCLUDED.github_username),github_profile_url=COALESCE(users.github_profile_url,EXCLUDED.github_profile_url),github_connected_at=COALESCE(users.github_connected_at,EXCLUDED.github_connected_at)
    RETURNING id INTO maya_id;
  INSERT INTO users(org_id,auth_subject,email,name,employee_code,employment_type,role_title,department_id,team_id,manager_id,timezone,status,start_date,github_username,github_profile_url,github_connected_at)
    VALUES(o,'qevn-demo-arjun','arjun.demo@qevn.local','Arjun Demo','DEMO-002','intern','Software Engineer Intern',v_dept_id,v_team_id,maya_id,'Asia/Kolkata','active',DATE '2026-02-02','arjun-dev','https://github.com/arjun-dev',now())
    ON CONFLICT(auth_subject) DO UPDATE SET name=EXCLUDED.name,employment_type=EXCLUDED.employment_type,role_title=EXCLUDED.role_title,status='active',department_id=v_dept_id,team_id=v_team_id,manager_id=maya_id,github_username=COALESCE(users.github_username,EXCLUDED.github_username),github_profile_url=COALESCE(users.github_profile_url,EXCLUDED.github_profile_url),github_connected_at=COALESCE(users.github_connected_at,EXCLUDED.github_connected_at)
    RETURNING id INTO arjun_id;
  INSERT INTO users(org_id,auth_subject,email,name,employee_code,employment_type,role_title,department_id,team_id,manager_id,timezone,status,start_date,github_username,github_profile_url,github_connected_at)
    VALUES(o,'qevn-demo-neha','neha.intern@qevn.local','Neha Verma','DEMO-003','intern','Frontend Intern',v_dept_id,v_team_id,maya_id,'Asia/Kolkata','active',DATE '2026-03-01','neha-verma-dev','https://github.com/neha-verma-dev',now())
    ON CONFLICT(auth_subject) DO UPDATE SET name=EXCLUDED.name,employment_type=EXCLUDED.employment_type,role_title=EXCLUDED.role_title,status='active',department_id=v_dept_id,team_id=v_team_id,manager_id=maya_id,github_username=COALESCE(users.github_username,EXCLUDED.github_username),github_profile_url=COALESCE(users.github_profile_url,EXCLUDED.github_profile_url),github_connected_at=COALESCE(users.github_connected_at,EXCLUDED.github_connected_at)
    RETURNING id INTO neha_id;
  INSERT INTO users(org_id,auth_subject,email,name,employee_code,employment_type,role_title,department_id,team_id,manager_id,timezone,status,start_date,github_username,github_profile_url,github_connected_at)
    VALUES(o,'qevn-demo-rohan','rohan.intern@qevn.local','Rohan Mehta','DEMO-004','intern','Backend Intern',v_dept_id,v_team_id,admin_id,'Asia/Kolkata','active',DATE '2026-03-10','rohan-codes','https://github.com/rohan-codes',now())
    ON CONFLICT(auth_subject) DO UPDATE SET name=EXCLUDED.name,employment_type=EXCLUDED.employment_type,role_title=EXCLUDED.role_title,status='active',department_id=v_dept_id,team_id=v_team_id,manager_id=admin_id,github_username=COALESCE(users.github_username,EXCLUDED.github_username),github_profile_url=COALESCE(users.github_profile_url,EXCLUDED.github_profile_url),github_connected_at=COALESCE(users.github_connected_at,EXCLUDED.github_connected_at)
    RETURNING id INTO rohan_id;

  -- Assign starter roles if not yet assigned
  IF NOT EXISTS (SELECT 1 FROM user_roles WHERE user_id=maya_id AND revoked_at IS NULL) THEN
    INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (maya_id,r_lead,admin_id) ON CONFLICT DO NOTHING;
    INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (maya_id,r_emp,admin_id) ON CONFLICT DO NOTHING;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM user_roles WHERE user_id=arjun_id AND revoked_at IS NULL) THEN
    INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (arjun_id,r_emp,admin_id) ON CONFLICT DO NOTHING;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM user_roles WHERE user_id=neha_id AND revoked_at IS NULL) THEN
    INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (neha_id,r_emp,admin_id) ON CONFLICT DO NOTHING;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM user_roles WHERE user_id=rohan_id AND revoked_at IS NULL) THEN
    INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (rohan_id,r_emp,admin_id) ON CONFLICT DO NOTHING;
  END IF;

  -- Existing published role template (do not mutate its KRAs/KPIs since published versions are immutable)
  INSERT INTO role_templates(org_id,key,name,status) VALUES(o,'demo-product-analyst','Demo Product Analyst','active')
    ON CONFLICT(org_id,key) DO UPDATE SET name=EXCLUDED.name RETURNING id INTO v_template_id;
  INSERT INTO role_template_versions(template_id,version,purpose,responsibilities,competencies,weighting_mode,status,effective_from,published_by,published_at,created_by)
    VALUES(v_template_id,1,'Local demonstration role','["Turn customer needs into clear product insights"]'::jsonb,'["Analysis","Communication"]'::jsonb,'sum_100','draft',DATE '2026-01-01',admin_id,now(),admin_id)
    ON CONFLICT(template_id,version) DO UPDATE SET purpose=EXCLUDED.purpose RETURNING id INTO version_id;
  INSERT INTO kras(template_version_id,name,description,weight,position)
    SELECT version_id,'Customer insight','Translate feedback into useful findings',1.0,1
    WHERE NOT EXISTS(SELECT 1 FROM kras WHERE template_version_id=version_id AND name='Customer insight')
    RETURNING id INTO v_kra_id;
  IF v_kra_id IS NULL THEN SELECT id INTO v_kra_id FROM kras WHERE template_version_id=version_id AND name='Customer insight' LIMIT 1; END IF;
  INSERT INTO kpis(kra_id,name,description,metric_type,direction,unit,target,cadence,aggregation,weight,cap_pct,evidence_rule)
    SELECT v_kra_id,'Validated research findings','Share of planned findings reviewed by stakeholders','percentage','higher_is_better','%',80,'quarterly','average',1.0,120,'{"required":false}'::jsonb
    WHERE NOT EXISTS(SELECT 1 FROM kpis WHERE kpis.kra_id=v_kra_id AND name='Validated research findings');
  SELECT id INTO v_kpi_id FROM kpis WHERE kpis.kra_id=v_kra_id AND name='Validated research findings' LIMIT 1;
  UPDATE role_template_versions SET status='published' WHERE id=version_id AND status='draft';

  -- Second role template (Software / Automation Engineer, PRD Appendix A.4) with 2 KRAs & 3 KPIs summing to 100%
  IF NOT EXISTS (SELECT 1 FROM role_templates WHERE org_id=o AND key='demo-software-engineer') THEN
    INSERT INTO role_templates(org_id,key,name,status) VALUES(o,'demo-software-engineer','Software / Automation Engineer','active') RETURNING id INTO eng_tpl_id;
    INSERT INTO role_template_versions(template_id,version,purpose,responsibilities,competencies,weighting_mode,status,effective_from,published_by,published_at,created_by)
      VALUES(eng_tpl_id,1,'Build and release scoped product and automation deliverables reliably.','["Build scoped product features to acceptance criteria","Maintain test coverage and production reliability"]'::jsonb,'["Systems Design","Testing & Quality","Ownership"]'::jsonb,'sum_100','draft',DATE '2026-01-01',admin_id,now(),admin_id)
      RETURNING id INTO eng_ver_id;
    INSERT INTO kras(template_version_id,name,description,weight,position)
      VALUES(eng_ver_id,'Delivery & Execution','Build and release scoped milestones on schedule',60,1) RETURNING id INTO eng_kra1_id;
    INSERT INTO kras(template_version_id,name,description,weight,position)
      VALUES(eng_ver_id,'Reliability & Quality','Maintain code quality, review outcomes and low defect escape',40,2) RETURNING id INTO eng_kra2_id;
    INSERT INTO kpis(kra_id,name,description,metric_type,direction,unit,target,cadence,aggregation,weight,cap_pct,evidence_rule)
      VALUES
        (eng_kra1_id,'Accepted milestones delivered','Milestones accepted vs planned for the cycle','number','higher_is_better','milestones',8,'quarterly','sum',50,120,'{"required":true}'::jsonb),
        (eng_kra1_id,'Average PR review turnaround','Mean hours from PR submission to review completion','duration','lower_is_better','hours',12,'weekly','average',50,120,'{"required":false}'::jsonb),
        (eng_kra2_id,'First-pass acceptance rate','Percentage of submitted deliverables accepted without rework','percentage','higher_is_better','%',85,'quarterly','average',100,120,'{"required":false}'::jsonb);
    UPDATE role_template_versions SET status='published' WHERE id=eng_ver_id;

    SELECT id INTO eng_kpi1_id FROM kpis WHERE kra_id=eng_kra1_id AND name='Accepted milestones delivered' LIMIT 1;
    SELECT id INTO eng_kpi2_id FROM kpis WHERE kra_id=eng_kra1_id AND name='Average PR review turnaround' LIMIT 1;
    SELECT id INTO eng_kpi3_id FROM kpis WHERE kra_id=eng_kra2_id AND name='First-pass acceptance rate' LIMIT 1;

    INSERT INTO role_assignments(user_id,template_version_id,effective_from,assigned_by)
      VALUES (arjun_id,eng_ver_id,DATE '2026-02-02',admin_id);
  END IF;

  INSERT INTO role_assignments(user_id,template_version_id,effective_from,assigned_by)
    SELECT maya_id,version_id,DATE '2026-01-01',admin_id
    WHERE NOT EXISTS(SELECT 1 FROM role_assignments WHERE user_id=maya_id AND template_version_id=version_id AND effective_to IS NULL);

  INSERT INTO goal_cycles(org_id,name,start_date,end_date,frequency,status,review_owner_id)
    SELECT o,'Q4 2026 Demo Review',DATE '2026-10-01',DATE '2026-12-31','quarterly','active',admin_id
    WHERE NOT EXISTS(SELECT 1 FROM goal_cycles WHERE org_id=o AND name='Q4 2026 Demo Review')
    RETURNING id INTO v_cycle_id;
  IF v_cycle_id IS NULL THEN SELECT id INTO v_cycle_id FROM goal_cycles WHERE org_id=o AND name='Q4 2026 Demo Review' LIMIT 1; END IF;

  IF NOT EXISTS(SELECT 1 FROM cycle_kpi_assignments WHERE cycle_kpi_assignments.cycle_id=v_cycle_id AND user_id=maya_id AND cycle_kpi_assignments.kpi_id=v_kpi_id) THEN
    INSERT INTO cycle_kpi_assignments(cycle_id,user_id,kpi_id,template_version_id,effective_from,target,target_level,kpi_snapshot)
    VALUES(v_cycle_id,maya_id,v_kpi_id,version_id,DATE '2026-10-01',80,'org',
      jsonb_build_object('kra_id',v_kra_id::text,'kra_name','Customer insight','kra_weight','1.0','kpi_name','Validated research findings','metric_type','percentage','direction','higher_is_better','target','80','kw','1.0','weight','1.0','cadence','quarterly','aggregation','average','unit','%'))
    RETURNING id INTO v_assignment_id;
  ELSE SELECT id INTO v_assignment_id FROM cycle_kpi_assignments WHERE cycle_kpi_assignments.cycle_id=v_cycle_id AND user_id=maya_id AND cycle_kpi_assignments.kpi_id=v_kpi_id ORDER BY revision DESC LIMIT 1; END IF;

  IF NOT EXISTS(SELECT 1 FROM kpi_actuals WHERE kpi_actuals.assignment_id=v_assignment_id) THEN
    INSERT INTO kpi_actuals(assignment_id,value,source,evidence,entered_by,approved_by,approved_at)
    VALUES(v_assignment_id,72,'demo_seed','[{"kind":"note","note":"Fictional sample result for the local demo."}]'::jsonb,maya_id,admin_id,now());
    INSERT INTO kpi_actual_reviews(actual_id,reviewer_id,decision,comment)
    SELECT id,admin_id,'approved','Demo approval' FROM kpi_actuals WHERE kpi_actuals.assignment_id=v_assignment_id ORDER BY entered_at DESC LIMIT 1;
  END IF;

  -- Ensure Arjun's KPI assignments are also present in the active demo cycle if Software Engineer template was added
  IF eng_ver_id IS NOT NULL THEN
    INSERT INTO cycle_kpi_assignments(cycle_id,user_id,kpi_id,template_version_id,effective_from,target,target_level,kpi_snapshot)
    SELECT v_cycle_id, arjun_id, k.id, eng_ver_id, DATE '2026-10-01', k.target, 'template',
      jsonb_build_object('kra_id',kr.id::text,'kra_name',kr.name,'kra_weight',kr.weight::text,'kpi_name',k.name,'metric_type',k.metric_type,'direction',k.direction,'target',k.target::text,'kw',k.weight::text,'weight',k.weight::text,'cadence',k.cadence,'aggregation',k.aggregation,'unit',k.unit)
    FROM kpis k JOIN kras kr ON kr.id=k.kra_id
    WHERE kr.template_version_id=eng_ver_id
      AND NOT EXISTS (SELECT 1 FROM cycle_kpi_assignments cka WHERE cka.cycle_id=v_cycle_id AND cka.user_id=arjun_id AND cka.kpi_id=k.id);
  END IF;

  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: prepare customer insight brief') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: prepare customer insight brief','Summarize three fictional customer interviews and note the evidence behind each finding.','in_progress','high','research',ARRAY['demo','research'],maya_id,maya_id,v_team_id,now(),now()+interval '5 days',v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id)
    RETURNING id INTO task_id;
    INSERT INTO task_acceptance_items(task_id,text) VALUES(task_id,'Three findings are written in plain language'),(task_id,'Each finding has a source note');
  END IF;
  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: review onboarding findings') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: review onboarding findings','Review the fictional onboarding findings and leave a decision with concise feedback.','submitted_for_review','medium','review',ARRAY['demo','review'],arjun_id,arjun_id,v_team_id,now()-interval '2 days',now()+interval '2 days',v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id)
    RETURNING id INTO task_id;
    INSERT INTO task_acceptance_items(task_id,text,is_met) VALUES(task_id,'Findings have a clear source',true),(task_id,'Recommended next step is included',true);
  END IF;

  -- Holiday calendar sample
  INSERT INTO calendar_days(org_id,day,kind,expected_fraction)
  VALUES (o, DATE '2026-12-25', 'holiday', 0)
  ON CONFLICT (org_id, day) DO NOTHING;

  -- Historical completed attendance day for Maya (2026-12-11, 2h30m + 30m break + 3h30m = 6h net) — does NOT touch today's timer
  IF NOT EXISTS (SELECT 1 FROM attendance_segments WHERE user_id=maya_id AND workday=DATE '2026-12-11') THEN
    t_base := TIMESTAMPTZ '2026-12-11 04:00:00+00';
    INSERT INTO attendance_segments(user_id,workday,kind,break_type,started_at,ended_at,device_id,end_reason)
    VALUES
      (maya_id, DATE '2026-12-11', 'work', NULL, t_base, t_base + interval '150 minutes', 'demo-web', 'break'),
      (maya_id, DATE '2026-12-11', 'break', 'meal', t_base + interval '150 minutes', t_base + interval '180 minutes', 'demo-web', 'resume'),
      (maya_id, DATE '2026-12-11', 'work', NULL, t_base + interval '180 minutes', t_base + interval '390 minutes', 'demo-web', 'target_reached');
    INSERT INTO attendance_days(user_id,workday,timezone,target_seconds,net_seconds,break_seconds,gap_seconds,overtime_seconds,adjustment_seconds,status,target_met_at)
    VALUES (maya_id, DATE '2026-12-11', 'Asia/Kolkata', 21600, 21600, 1800, 0, 0, 0, 'target_met', t_base + interval '390 minutes')
    ON CONFLICT (user_id, workday) DO NOTHING;
  END IF;

  -- Sample pending attendance correction from Arjun for 2026-12-11
  IF NOT EXISTS (SELECT 1 FROM attendance_corrections WHERE user_id=arjun_id AND workday=DATE '2026-12-11') THEN
    INSERT INTO attendance_corrections(user_id,workday,proposed_delta_work_seconds,reason,status)
    VALUES (arjun_id, DATE '2026-12-11', 1800, 'Forgot to click Resume Work after afternoon break.', 'pending');
  END IF;

  -- Sample EOD update for Maya on 2026-12-11
  INSERT INTO eod_updates(user_id,workday,body)
  VALUES (maya_id, DATE '2026-12-11', '{"accomplishments":["Synthesized 3 customer discovery interviews","Reviewed Arjun onboarding deliverable"],"blockers":[],"next_priorities":["Finalize customer insight brief for review"]}'::jsonb)
  ON CONFLICT (user_id, workday) DO NOTHING;

  -- Sample notification for admin
  INSERT INTO notifications(recipient_id,event,dedupe_key,payload)
  VALUES (admin_id,'task.submit','demo:task:onboarding:submitted',jsonb_build_object('title','Demo: review onboarding findings','message','Arjun Demo submitted a task for review'))
  ON CONFLICT DO NOTHING;

  -- Additional Admin-assigned demo tasks for Intern & Dev so queues and analytics are immediately populated
  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: implement GitHub commit analytics widget') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: implement GitHub commit analytics widget','Connect repository commits, pushes, and PR events to the live analytics chart.','assigned','high','engineering',ARRAY['demo','github'],arjun_id,arjun_id,v_team_id,now(),now()+interval '3 days',v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id)
    RETURNING id INTO task_id;
    INSERT INTO task_acceptance_items(task_id,text) VALUES(task_id,'Commit and push events render on chart'),(task_id,'Repo link opens external GitHub repository');
    INSERT INTO notifications(recipient_id,event,dedupe_key,payload)
    VALUES (arjun_id,'task.assigned','demo:task:github-widget:assigned',jsonb_build_object('task_id',task_id::text,'title','Demo: implement GitHub commit analytics widget','priority','high','assigned_by_name','QEVN Local Admin','message','QEVN Local Admin assigned you task "Demo: implement GitHub commit analytics widget" (high priority)'))
    ON CONFLICT DO NOTHING;
  END IF;

  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: audit intern sprint checklist') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,accepted_at,accepted_by,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: audit intern sprint checklist','Verify onboarding task acceptance items and sign off sprint readiness.','accepted_completed','medium','operations',ARRAY['demo','sprint'],maya_id,maya_id,v_team_id,now()-interval '4 days',now()-interval '1 day',now()-interval '20 hours',admin_id,v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id)
    RETURNING id INTO task_id;
    INSERT INTO task_acceptance_items(task_id,text,is_met) VALUES(task_id,'Sprint tasks verified',true);
  END IF;

  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: write API endpoint smoke tests') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: write API endpoint smoke tests','Add verification cases for break notifications and real-time event stream.','in_progress','medium','engineering',ARRAY['demo','qa'],arjun_id,arjun_id,v_team_id,now()-interval '1 day',now()+interval '4 days',v_cycle_id,maya_id,'reviewer','{"required":false}'::jsonb,admin_id)
    RETURNING id INTO task_id;
    INSERT INTO task_acceptance_items(task_id,text,is_met) VALUES(task_id,'Verify SSE connected event',true),(task_id,'Verify break notification reaches admin',false);
  END IF;

  -- Demo GitHub-connected project + historical commit/push/PR analytics
  IF NOT EXISTS (SELECT 1 FROM collab_projects WHERE org_id=o AND github_owner='octocat' AND github_repo='Hello-World') THEN
    INSERT INTO collab_projects(org_id,name,description,status,progress_pct,team_id,lead_id,github_repo_url,github_owner,github_repo,process_status,last_synced_at,github_meta,created_by)
    VALUES(
      o,
      'QEVN Core Platform & GitHub Sync',
      'Live engineering workspace tracking commits, pushes, pull requests, and sprint deliverables.',
      'active',
      62,
      v_team_id,
      admin_id,
      'https://github.com/octocat/Hello-World',
      'octocat',
      'Hello-World',
      'working',
      now(),
      '{"stars":2750,"open_issues":14,"default_branch":"master","language":"TypeScript"}'::jsonb,
      admin_id
    )
    ON CONFLICT DO NOTHING;
  END IF;

  INSERT INTO project_git_activities(project_id,org_id,event_type,external_id,sha,title,author_login,author_name,user_id,branch,html_url,state,commits_count,additions,deletions,files_changed,changed_files,occurred_at)
  SELECT cp.id, o, v.ev, v.eid, v.sha, v.ttl, v.alog, v.anm, v.uid, v.br, 'https://github.com/octocat/Hello-World', v.st, v.cnt, v.addn, v.deln, v.fcnt, v.cfiles::jsonb, v.ts
  FROM collab_projects cp
  CROSS JOIN (VALUES
    ('commit','demo-c1','a1b2c3d','feat: wire SSE live pulse stream into dashboard','arjun-dev','Arjun Demo',arjun_id,'main','committed',1,148,22,4,'["frontend/app/components/views/DashboardView.tsx","backend/app/realtime.py"]',now()-interval '6 days'),
    ('push','demo-p1','a1b2c3d','Push 3 commits to main (dashboard live metrics)','arjun-dev','Arjun Demo',arjun_id,'main','pushed',3,210,35,6,'["DashboardView.tsx","style.css","types.ts"]',now()-interval '5 days'),
    ('commit','demo-c2','b2c3d4e','fix: enforce break reason modal and admin alerts','maya-ops','Maya Demo',maya_id,'feat/break-alerts','committed',1,94,14,3,'["BreakReasonModal.tsx","attendance_service.py"]',now()-interval '4 days'),
    ('commit','demo-c4','d4e5f6a','feat: build SVG multi-series chart & responsive cards','neha-verma-dev','Neha Verma',neha_id,'feat/ui-graphs','committed',1,265,38,5,'["DashboardView.tsx","style.css"]',now()-interval '4 days'),
    ('push','demo-p3','d4e5f6a','Push 4 commits to feat/ui-graphs','neha-verma-dev','Neha Verma',neha_id,'feat/ui-graphs','pushed',4,280,41,5,'["DashboardView.tsx","TeamCollabView.tsx"]',now()-interval '3 days'),
    ('pull_request','demo-pr2','PR-14','PR #14: Dashboard graphs & intern work chart','neha-verma-dev','Neha Verma',neha_id,'feat/ui-graphs','merged',4,310,44,6,'["DashboardView.tsx","style.css"]',now()-interval '2 days'),
    ('commit','demo-c5','e5f6a7b','feat: add GitHub webhook HMAC verifier & commit sync','rohan-codes','Rohan Mehta',rohan_id,'feat/github-webhook','committed',1,192,16,3,'["backend/app/api/github.py","backend/app/services/github_sync.py"]',now()-interval '2 days'),
    ('push','demo-p4','e5f6a7b','Push 2 commits to feat/github-webhook','rohan-codes','Rohan Mehta',rohan_id,'feat/github-webhook','pushed',2,192,16,3,'["backend/app/api/github.py"]',now()-interval '1 day'),
    ('pull_request','demo-pr1','PR-12','PR #12: Real-time attendance & team collab hub','maya-ops','Maya Demo',maya_id,'feat/break-alerts','open',4,320,48,7,'["attendance_service.py","TeamCollabView.tsx"]',now()-interval '1 day'),
    ('pull_request','demo-pr3','PR-15','PR #15: Real-time GitHub intern commit tracker','rohan-codes','Rohan Mehta',rohan_id,'feat/github-webhook','open',3,240,28,4,'["github.py","worker.py"]',now()-interval '12 hours'),
    ('commit','demo-c3','c3d4e5f','perf: align KPI chart spacing and dark mode contrast','arjun-dev','Arjun Demo',arjun_id,'main','committed',1,68,12,2,'["style.css"]',now()-interval '8 hours'),
    ('commit','demo-c6','f6a7b8c','fix: intern scope filter on KPI forecast drawer','neha-verma-dev','Neha Verma',neha_id,'fix/forecast-drawer','committed',1,85,11,2,'["ForecastDrawer.tsx"]',now()-interval '5 hours'),
    ('push','demo-p2','c3d4e5f','Push 2 commits to main (chart layout polish)','qevn-admin','QEVN Local Admin',admin_id,'main','pushed',2,115,19,3,'["style.css","DashboardView.tsx"]',now()-interval '3 hours'),
    ('push','demo-p5','f6a7b8c','Push 2 commits to main (intern analytics & tests)','arjun-dev','Arjun Demo',arjun_id,'main','pushed',2,134,18,4,'["DashboardView.tsx","test_github_tracking.py"]',now()-interval '1 hour')
  ) AS v(ev,eid,sha,ttl,alog,anm,uid,br,st,cnt,addn,deln,fcnt,cfiles,ts)
  WHERE cp.org_id=o AND cp.github_owner='octocat' AND cp.github_repo='Hello-World'
  ON CONFLICT (project_id, event_type, external_id) DO UPDATE SET
    user_id=COALESCE(project_git_activities.user_id, EXCLUDED.user_id),
    files_changed=GREATEST(project_git_activities.files_changed, EXCLUDED.files_changed),
    changed_files=CASE WHEN jsonb_array_length(project_git_activities.changed_files)=0 THEN EXCLUDED.changed_files ELSE project_git_activities.changed_files END;

  -- Demo tasks for Neha & Rohan interns
  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: design SVG progress & velocity graphs') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: design SVG progress & velocity graphs','Deliver responsive bar, trend, and donut SVG widgets on dashboard.','in_progress','high','frontend',ARRAY['demo','ui'],neha_id,neha_id,v_team_id,now()-interval '2 days',now()+interval '2 days',v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id);
  END IF;
  IF NOT EXISTS(SELECT 1 FROM tasks WHERE org_id=o AND title='Demo: wire GitHub webhook & worker auto-sync') THEN
    INSERT INTO tasks(org_id,title,description,status,priority,category,tags,original_assignee_id,primary_owner_id,team_queue_id,start_at,due_at,cycle_id,reviewer_id,approval_mode,evidence_rule,created_by)
    VALUES(o,'Demo: wire GitHub webhook & worker auto-sync','Implement /github/webhook and periodic worker sync for linked repos.','submitted_for_review','high','backend',ARRAY['demo','github'],rohan_id,rohan_id,v_team_id,now()-interval '3 days',now()+interval '1 day',v_cycle_id,admin_id,'reviewer','{"required":false}'::jsonb,admin_id);
  END IF;
END $$;
COMMIT;
