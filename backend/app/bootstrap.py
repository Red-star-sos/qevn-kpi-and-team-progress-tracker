"""Create the first organization and Super Admin against an existing RS256 identity subject.

Run once after the database schema is initialized: python -m app.bootstrap
"""
import asyncio,os
from sqlalchemy import text
from app.api.deps import engine

MODULES=('org','roles','cycles','goals','tasks','attendance','reports','audit')
ACTIONS=('view','create','edit','delete','assign','approve','export')

async def main():
    org_name=os.environ['BOOTSTRAP_ORG_NAME']; subject=os.environ['BOOTSTRAP_SUBJECT']
    email=os.environ['BOOTSTRAP_EMAIL']; name=os.environ['BOOTSTRAP_NAME']; timezone=os.getenv('BOOTSTRAP_TIMEZONE','Asia/Kolkata')
    async with engine.begin() as conn:
        exists=(await conn.execute(text("SELECT id FROM organizations WHERE name=:n"),{'n':org_name})).scalar()
        if exists: raise SystemExit('Organization already exists; bootstrap is one-time.')
        org=(await conn.execute(text("INSERT INTO organizations(name,timezone) VALUES (:n,:tz) RETURNING id"),{'n':org_name,'tz':timezone})).scalar_one()
        user=(await conn.execute(text("INSERT INTO users(org_id,auth_subject,email,name,employment_type,timezone,status) VALUES (:o,:s,:e,:n,'employee',:tz,'active') RETURNING id"),{'o':org,'s':subject,'e':email,'n':name,'tz':timezone})).scalar_one()
        role=(await conn.execute(text("INSERT INTO roles(org_id,key,name,is_system,is_super_admin) VALUES (:o,'super_admin','Super Admin',true,true) RETURNING id"),{'o':org})).scalar_one()
        await conn.execute(text("INSERT INTO role_permissions(role_id,module,action,scope) VALUES (:r,:m,:a,'org_wide')"),[{'r':role,'m':m,'a':a} for m in MODULES for a in ACTIONS])
        await conn.execute(text("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (:u,:r,:u)"),{'u':user,'r':role})
        await conn.execute(text("INSERT INTO attendance_policies(org_id,group_key,timezone) VALUES (:o,'default',:tz)"),{'o':org,'tz':timezone})
        await conn.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,source) VALUES (:o,:u,'organization.bootstrapped','organization',:entity,CAST(:j AS jsonb),'bootstrap')"),{'o':org,'u':user,'entity':str(org),'j':'{"status":"active"}'})
    await engine.dispose()
    print(f'Bootstrapped {org_name}; first admin user id: {user}')

if __name__=='__main__': asyncio.run(main())
