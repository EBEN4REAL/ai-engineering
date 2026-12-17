"""Local tenant/workspace authority. Identity provisioning stays outside the engine."""
import json
import time
import uuid

from production.contracts import AuthorizationError, identifier


ROLES = {
    'owner': {'project:write', 'production:create', 'production:read', 'production:cancel', 'production:resume', 'production:approve', 'artifact:read', 'membership:write'},
    'admin': {'project:write', 'production:create', 'production:read', 'production:cancel', 'production:resume', 'production:approve', 'artifact:read', 'membership:write'},
    'editor': {'project:write', 'production:create', 'production:read', 'production:cancel', 'production:resume', 'artifact:read'},
    'viewer': {'production:read', 'artifact:read'},
}


def platform(principal):
    if 'platform:admin' not in principal.scopes:
        raise AuthorizationError('platform authority required')


def audit(db, tenant, actor, action, details):
    from production.security import redact
    db.execute('INSERT INTO saas_audit(tenant,actor,action,details,created) VALUES(?,?,?,?,?)',
               (tenant, actor, action, json.dumps(redact(details), sort_keys=True), time.time()))


class TenantAccess:
    def __init__(self, jobs):
        self.jobs = jobs
        with jobs.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS tenant_organizations(id TEXT PRIMARY KEY,name TEXT NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS saas_users(subject TEXT PRIMARY KEY,active INTEGER NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,name TEXT NOT NULL,settings TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS memberships(workspace TEXT NOT NULL,tenant TEXT NOT NULL,subject TEXT NOT NULL,role TEXT NOT NULL,active INTEGER NOT NULL,PRIMARY KEY(workspace,subject));
            CREATE TABLE IF NOT EXISTS tenant_settings(tenant TEXT PRIMARY KEY,settings TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS saas_audit(id INTEGER PRIMARY KEY,tenant TEXT NOT NULL,actor TEXT NOT NULL,action TEXT NOT NULL,details TEXT NOT NULL,created REAL NOT NULL);
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON saas_audit BEGIN SELECT RAISE(ABORT,'append-only audit'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON saas_audit BEGIN SELECT RAISE(ABORT,'append-only audit'); END;
            ''')

    def provision(self, principal, tenant, name, owner):
        platform(principal)
        identifier(tenant)
        if not isinstance(owner, str) or not 1 <= len(owner) <= 200 or not isinstance(name, str) or not 1 <= len(name) <= 200:
            raise ValueError('bounded organization name and trusted identity subject required')
        workspace = uuid.uuid4().hex
        with self.jobs.transaction() as db:
            db.execute('INSERT INTO tenant_organizations VALUES(?,?,?)', (tenant, name, time.time()))
            db.execute('INSERT OR IGNORE INTO saas_users VALUES(?,1,?)', (owner, time.time()))
            db.execute('INSERT INTO workspaces(id,tenant,name) VALUES(?,?,?)', (workspace, tenant, 'Default'))
            db.execute('INSERT INTO memberships VALUES(?,?,?,?,1)', (workspace, tenant, owner, 'owner'))
            audit(db, tenant, principal.subject, 'organization.provisioned', {'workspace': workspace, 'owner': owner})
        return workspace

    def require(self, principal, workspace, action, db=None):
        principal.require(action)
        if db is None:
            with self.jobs.connection() as connection:
                return self.require(principal, workspace, action, connection)
        row = db.execute('SELECT tenant FROM workspaces WHERE id=? AND tenant=?', (workspace, principal.tenant_id)).fetchone()
        if not row:
            raise AuthorizationError('workspace not found or access denied')
        if 'platform:admin' in principal.scopes:
            return
        member = db.execute('SELECT m.role FROM memberships m JOIN saas_users u ON u.subject=m.subject WHERE m.workspace=? AND m.tenant=? AND m.subject=? AND m.active=1 AND u.active=1',
                            (workspace, principal.tenant_id, principal.subject)).fetchone()
        if not member or action not in ROLES.get(member['role'], set()):
            raise AuthorizationError('workspace permission denied')

    def create_workspace(self, principal, name, source_workspace):
        if not isinstance(name,str) or not 1<=len(name)<=200:
            raise ValueError('bounded workspace name required')
        key=uuid.uuid4().hex
        with self.jobs.transaction() as db:
            self.require(principal,source_workspace,'membership:write',db)
            db.execute('INSERT INTO workspaces(id,tenant,name) VALUES(?,?,?)',(key,principal.tenant_id,name))
            db.execute('INSERT INTO memberships VALUES(?,?,?,?,1)',(key,principal.tenant_id,principal.subject,'owner'))
            audit(db,principal.tenant_id,principal.subject,'workspace.created',{'workspace':key,'name':name})
        return key

    def membership(self, principal, workspace, subject, role, active=True):
        if role not in ROLES or not isinstance(subject, str) or not 1 <= len(subject) <= 200:
            raise ValueError('valid role and subject required')
        with self.jobs.transaction() as db:
            self.require(principal, workspace, 'membership:write', db)
            old = db.execute('SELECT role,active FROM memberships WHERE workspace=? AND subject=?', (workspace, subject)).fetchone()
            caller = db.execute('SELECT role FROM memberships WHERE workspace=? AND subject=?', (workspace, principal.subject)).fetchone()
            if (role == 'owner' or (old and old['role'] == 'owner')) and 'platform:admin' not in principal.scopes and (not caller or caller['role'] != 'owner'):
                raise AuthorizationError('only an owner may manage owners')
            if old and old['role'] == 'owner' and old['active'] and (role != 'owner' or not active):
                count = db.execute("SELECT count(*) FROM memberships WHERE workspace=? AND role='owner' AND active=1", (workspace,)).fetchone()[0]
                if count <= 1:
                    raise ValueError('workspace must retain an active owner')
            db.execute('INSERT OR IGNORE INTO saas_users VALUES(?,1,?)', (subject, time.time()))
            db.execute('INSERT OR REPLACE INTO memberships VALUES(?,?,?,?,?)', (workspace, principal.tenant_id, subject, role, int(active)))
            audit(db, principal.tenant_id, principal.subject, 'membership.changed', {'workspace': workspace, 'subject': subject, 'role': role, 'active': bool(active)})

    def settings(self, tenant):
        with self.jobs.connection() as db:
            row = db.execute('SELECT settings FROM tenant_settings WHERE tenant=?', (tenant,)).fetchone()
        return json.loads(row[0]) if row else {}

    def configure(self, principal, tenant, *, settings, max_running_jobs, max_upload_bytes, reason):
        platform(principal)
        identifier(tenant)
        if not reason or not 1 <= max_running_jobs <= 100 or not 1 <= max_upload_bytes <= 1_000_000_000:
            raise ValueError('bounded tenant quotas and audit reason required')
        if set(settings) - {'allowed_profiles', 'retention_days'} or not set(settings.get('allowed_profiles', ['eco', 'balanced', 'performance'])) <= {'eco', 'balanced', 'performance'}:
            raise ValueError('tenant settings may only select production policies')
        if not 1 <= settings.get('retention_days', 30) <= 365:
            raise ValueError('invalid retention policy')
        with self.jobs.transaction() as db:
            db.execute('INSERT OR REPLACE INTO tenant_settings VALUES(?,?)', (tenant, json.dumps(settings)))
            db.execute('INSERT OR REPLACE INTO tenant_limits VALUES(?,?,?)', (tenant, max_running_jobs, max_upload_bytes))
            audit(db, tenant, principal.subject, 'tenant.policy', {'settings': settings, 'max_running_jobs': max_running_jobs, 'max_upload_bytes': max_upload_bytes, 'reason': reason})

    def events(self, principal, limit=100):
        principal.require('audit:read')
        if 'platform:admin' not in principal.scopes:
            raise AuthorizationError('audit access requires platform authority in this foundation')
        if not 1 <= limit <= 100:
            raise ValueError('bounded pagination required')
        with self.jobs.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM saas_audit WHERE tenant=? ORDER BY id DESC LIMIT ?', (principal.tenant_id, limit))]
