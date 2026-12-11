// Create the organizations and users listed in init.users, set their roles, and
// set the password of each one listed with a passwordKey. Runs in the web image,
// which has bcryptjs and the Prisma client. One transaction: a failure changes
// nothing. Never deletes anyone, and never logs a password.
const fs = require('node:fs');
const path = require('node:path');

const ROLES = ['OWNER', 'ADMIN', 'MEMBER', 'VIEWER', 'NONE'];

// pnpm does not link bcryptjs where a plain require can find it.
function loadBcrypt(store = '/app/node_modules/.pnpm') {
  const found = fs.readdirSync(store).find((name) => name.startsWith('bcryptjs@'));
  if (!found) throw new Error(`bcryptjs not found in ${store}`);
  return require(path.join(store, found, 'node_modules/bcryptjs'));
}

function checkPassword(email, password) {
  if (password.length < 8) throw new Error(`the password for ${email} must be at least 8 characters, as Langfuse requires`);
  // bcrypt ignores everything after 72 bytes, so a longer password could change without effect.
  if (Buffer.byteLength(password) > 72) throw new Error(`the password for ${email} must be at most 72 bytes`);
}

// One entry per person, with their memberships. Checked before any write.
// The password of entry i is in env[LANGFUSE_USER_PASSWORD_<i>].
function readUsers(list, env) {
  if (!Array.isArray(list) || list.length === 0) throw new Error('init.users lists nobody');
  const people = new Map();
  const pairs = new Set();
  list.forEach((entry, index) => {
    const where = `init.users[${index}]`;
    const email = String(entry.email || '').trim().toLowerCase();
    // Langfuse looks addresses up in lower case.
    if (!/^[^@\s]+@[^@\s]+$/.test(email)) throw new Error(`${where}: email is not an address`);
    const organization = String(entry.organization || '').trim();
    if (!organization) throw new Error(`${where}: organization is required`);
    if (!ROLES.includes(entry.role)) throw new Error(`${where}: role must be one of ${ROLES.join(', ')}`);
    if (pairs.has(`${email}\n${organization}`)) throw new Error(`${where}: ${email} is listed twice in ${organization}`);
    pairs.add(`${email}\n${organization}`);
    const person = people.get(email) || { email, name: null, passwordKey: null, password: null, memberships: [] };
    if (entry.name) {
      if (person.name !== null && person.name !== entry.name) throw new Error(`${where}: ${email} is listed with two names`);
      person.name = entry.name;
    }
    if (entry.passwordKey) {
      if (person.passwordKey !== null && person.passwordKey !== entry.passwordKey) throw new Error(`${where}: ${email} is listed with two passwordKeys`);
      const password = env[`LANGFUSE_USER_PASSWORD_${index}`];
      if (typeof password !== 'string') throw new Error(`${where}: the password for ${email} is missing`);
      checkPassword(email, password);
      person.passwordKey = entry.passwordKey;
      person.password = password;
    }
    person.memberships.push({ organization, role: entry.role });
    people.set(email, person);
  });
  return [...people.values()];
}

// Langfuse 4.95 keeps an organization role twice: in organization_memberships
// and as an untagged, permanent role assignment. A deferred trigger refuses a
// commit where they disagree, so both change together. Insert triggers fill the
// legacy columns. Recheck after a Langfuse upgrade.
async function setRole(db, orgId, userId, role) {
  await db.organizationMembership.upsert({
    where: { orgId_userId: { orgId, userId } },
    create: { orgId, userId, role },
    update: { role },
  });
  const ownerId = `organization/${orgId}`;
  const held = await db.roleAssignment.findMany({ where: { userId, ownerId, expiresAt: null }, select: { id: true, tags: true } });
  const ids = held.filter((assignment) => !assignment.tags || assignment.tags.length === 0).map((assignment) => assignment.id);
  if (ids.length > 0) await db.roleAssignment.deleteMany({ where: { id: { in: ids } } });
  await db.roleAssignment.create({
    data: { orgId, ownerId, principalId: `user/${userId}`, userId, roleId: `system/${role}`, systemRole: role },
  });
}

// db is a Prisma transaction client. Returns the lines to log.
async function syncUsers({ db, bcrypt, people, now = () => new Date() }) {
  const lines = [];
  const names = [...new Set(people.flatMap((person) => person.memberships.map((m) => m.organization)))].sort();
  const orgs = new Map();
  for (const org of await db.organization.findMany({ where: { name: { in: names } }, select: { id: true, name: true } })) {
    if (orgs.has(org.name)) throw new Error(`Langfuse has more than one organization named ${org.name}; rename one first`);
    orgs.set(org.name, org.id);
  }
  const emails = people.map((person) => person.email);
  const users = new Map((await db.user.findMany({ where: { email: { in: emails } }, select: { id: true, email: true, password: true } }))
    .map((user) => [user.email, user]));
  const orgNames = new Map([...orgs].map(([name, id]) => [id, name]));
  const current = new Map(); // organization name -> member (email, or user id without one) -> role
  for (const name of names) current.set(name, new Map());
  const memberships = orgs.size === 0 ? [] : await db.organizationMembership.findMany({
    where: { orgId: { in: [...orgs.values()] } },
    select: { userId: true, orgId: true, role: true, user: { select: { email: true } } },
  });
  for (const m of memberships) current.get(orgNames.get(m.orgId)).set(m.user.email || `user ${m.userId}`, m.role);

  // Refuse before writing anything: every listed organization keeps an OWNER.
  const wanted = new Map(names.map((name) => [name, new Map()]));
  for (const person of people) for (const m of person.memberships) wanted.get(m.organization).set(person.email, m.role);
  for (const name of names) {
    const after = new Map([...current.get(name), ...wanted.get(name)]);
    if (![...after.values()].includes('OWNER')) throw new Error(`organization ${name} would have no OWNER; list one`);
  }

  for (const name of names) {
    if (orgs.has(name)) continue;
    orgs.set(name, (await db.organization.create({ data: { name }, select: { id: true } })).id);
    lines.push(`created organization ${name}`);
  }
  for (const person of people) {
    let user = users.get(person.email);
    if (!user) {
      const password = person.password === null ? null : await bcrypt.hash(person.password, 12);
      user = await db.user.create({ data: { email: person.email, name: person.name, password }, select: { id: true } });
      lines.push(`created user ${person.email} ${password ? 'with a password' : 'without a password'}`);
    } else if (person.password !== null) {
      if (user.password !== null && await bcrypt.compare(person.password, user.password)) {
        lines.push(`password for ${person.email}: unchanged`);
      } else {
        await db.user.update({
          where: { id: user.id },
          // Langfuse refuses sessions that began before sessionsExpiredAt.
          data: { password: await bcrypt.hash(person.password, 12), sessionsExpiredAt: now() },
        });
        lines.push(`password for ${person.email}: ${user.password === null ? 'set' : 'changed'}; signed out`);
      }
    }
    for (const m of person.memberships) {
      const before = current.get(m.organization).get(person.email);
      if (before === m.role) {
        lines.push(`${person.email} in ${m.organization}: ${m.role}, unchanged`);
        continue;
      }
      await setRole(db, orgs.get(m.organization), user.id, m.role);
      lines.push(`${person.email} in ${m.organization}: ${before ? `${before} -> ` : 'added as '}${m.role}`);
    }
  }
  for (const name of names) {
    for (const [member, role] of current.get(name)) {
      if (!wanted.get(name).has(member)) lines.push(`not listed, left alone: ${member} is ${role} in ${name}`);
    }
  }
  return lines;
}

// Keeps passwords and password hashes out of anything printed.
function redact(text, passwords) {
  let out = String(text).replace(/\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}/g, '[redacted]');
  for (const password of passwords) if (password) out = out.split(password).join('[redacted]');
  return out;
}

const passwordsInEnv = () => Object.entries(process.env)
  .filter(([name]) => name.startsWith('LANGFUSE_USER_PASSWORD_')).map(([, value]) => value);

async function main() {
  const people = readUsers(JSON.parse(process.env.LANGFUSE_USERS), process.env);
  const initOrgId = process.env.LANGFUSE_INIT_ORG_ID || '';
  const bcrypt = loadBcrypt();
  const { PrismaClient } = require('@prisma/client');
  const prisma = new PrismaClient({ log: [] });
  try {
    // On a first install web may still be migrating the database, or not yet
    // have made its own organization, which a listed one may name.
    for (let attempt = 1; attempt <= 60; attempt++) {
      let waiting;
      try {
        if (!initOrgId || await prisma.organization.findUnique({ where: { id: initOrgId }, select: { id: true } })) {
          const lines = await prisma.$transaction((db) => syncUsers({ db, bcrypt, people }), { maxWait: 10000, timeout: 180000 });
          for (const line of lines) console.log(redact(line, passwordsInEnv()));
          return;
        }
        waiting = `organization ${initOrgId} not made yet`;
      } catch (error) {
        // Only an unreachable or unmigrated database will fix itself.
        const notReady = error.name === 'PrismaClientInitializationError'
          || (error.name === 'PrismaClientKnownRequestError' && ['P1001', 'P1002', 'P1017', 'P2021', 'P2022'].includes(error.code));
        if (!notReady) throw error;
        waiting = `database not ready (${error.code || error.errorCode || error.name})`;
      }
      console.log(`waiting: ${waiting}`);
      await new Promise((resolve) => setTimeout(resolve, 5000));
    }
    throw new Error('the database was not ready in time');
  } finally {
    await prisma.$disconnect();
  }
}

if (process.env.LANGFUSE_SYNC_USERS === 'run') {
  main().then(() => process.exit(0), (error) => {
    console.error(redact(`${error.name}${error.code ? ` ${error.code}` : ''}: ${error.message}`, passwordsInEnv()));
    process.exit(1);
  });
} else {
  module.exports = { readUsers, syncUsers, redact };
}
