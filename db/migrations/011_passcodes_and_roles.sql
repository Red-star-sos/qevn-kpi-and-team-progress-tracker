-- 011: registration passcodes (hashed, per org/role) and canonical developer/intern roles.
-- Passcode rows themselves are seeded lazily by the API (scrypt hashing cannot be done in SQL).
CREATE TABLE IF NOT EXISTS role_passcodes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  role_key text NOT NULL CHECK (role_key IN ('admin','developer','intern')),
  passcode_hash text NOT NULL,
  is_active boolean NOT NULL DEFAULT true,
  single_use boolean NOT NULL DEFAULT false,
  uses_count integer NOT NULL DEFAULT 0,
  last_used_at timestamptz,
  rotated_at timestamptz,
  updated_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, role_key)
);

-- developer / intern roles for every existing org (idempotent)
INSERT INTO roles(org_id, key, name, description, is_system, is_super_admin)
SELECT o.id, 'developer', 'Developer', 'Developer (team member)', true, false
FROM organizations o
WHERE NOT EXISTS (SELECT 1 FROM roles r WHERE r.org_id = o.id AND r.key = 'developer');
INSERT INTO roles(org_id, key, name, description, is_system, is_super_admin)
SELECT o.id, 'intern', 'Intern', 'Intern', true, false
FROM organizations o
WHERE NOT EXISTS (SELECT 1 FROM roles r WHERE r.org_id = o.id AND r.key = 'intern');

WITH perms(role_key, module, action, scope) AS (VALUES
  ('developer','tasks','view','self'),('developer','tasks','create','self'),('developer','tasks','edit','self'),('developer','tasks','view','assigned'),
  ('developer','goals','view','self'),('developer','goals','edit','self'),
  ('developer','cycles','view','self'),
  ('developer','attendance','view','self'),('developer','attendance','create','self'),('developer','attendance','edit','self'),
  ('developer','reports','view','self'),('developer','reports','export','self'),
  ('intern','tasks','view','self'),('intern','tasks','edit','self'),('intern','tasks','view','assigned'),
  ('intern','goals','view','self'),('intern','goals','edit','self'),
  ('intern','cycles','view','self'),
  ('intern','attendance','view','self'),('intern','attendance','create','self'),('intern','attendance','edit','self'),
  ('intern','reports','view','self'))
INSERT INTO role_permissions(role_id, module, action, scope)
SELECT r.id, p.module, p.action, p.scope FROM roles r JOIN perms p ON p.role_key = r.key
WHERE r.key IN ('developer','intern')
ON CONFLICT DO NOTHING;
