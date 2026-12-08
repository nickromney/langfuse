// Set the first user's password to the one in the runtime Secret. Langfuse
// reads LANGFUSE_INIT_USER_PASSWORD only when it creates the user. Runs in the
// web image, which has bcryptjs and the Prisma client. Never logs the password.
const fs = require('node:fs');
const path = require('node:path');

// pnpm does not link bcryptjs where a plain require can find it.
function loadBcrypt(store = '/app/node_modules/.pnpm') {
  const found = fs.readdirSync(store).find((name) => name.startsWith('bcryptjs@'));
  if (!found) throw new Error(`bcryptjs not found in ${store}`);
  return require(path.join(store, found, 'node_modules/bcryptjs'));
}

async function syncPassword({ users, bcrypt, email, password, now = () => new Date() }) {
  if (password.length < 8) throw new Error('the password must be at least 8 characters, as Langfuse requires');
  // bcrypt ignores everything after 72 bytes, so a longer password could change without effect.
  if (Buffer.byteLength(password) > 72) throw new Error('the password must be at most 72 bytes');
  const user = await users.findUnique({ where: { email }, select: { id: true, password: true } });
  if (!user) return 'missing';
  if (user.password === null) throw new Error(`${email} signs in through an identity provider and has no password`);
  if (await bcrypt.compare(password, user.password)) return 'unchanged';
  await users.update({
    where: { id: user.id },
    // Langfuse refuses sessions that began before sessionsExpiredAt.
    data: { password: await bcrypt.hash(password, 12), sessionsExpiredAt: now() },
  });
  return 'changed';
}

async function main() {
  const email = process.env.LANGFUSE_INIT_USER_EMAIL.toLowerCase();
  const password = process.env.LANGFUSE_INIT_USER_PASSWORD;
  const bcrypt = loadBcrypt();
  const { PrismaClient } = require('@prisma/client');
  const prisma = new PrismaClient({ log: [] });
  // On a first install web may still be migrating the database.
  for (let attempt = 1; attempt <= 60; attempt++) {
    let result;
    try {
      result = await syncPassword({ users: prisma.user, bcrypt, email, password });
    } catch (error) {
      // Only database errors have a Prisma name; the rest will not fix themselves.
      if (!/^PrismaClient(Initialization|KnownRequest)Error$/.test(error.name)) throw error;
      result = `database not ready (${error.code || error.errorCode || error.name})`;
    }
    if (result === 'changed' || result === 'unchanged') {
      console.log(`password for ${email}: ${result}`);
      return prisma.$disconnect();
    }
    console.log(`waiting for ${email}: ${result}`);
    await new Promise((resolve) => setTimeout(resolve, 5000));
  }
  throw new Error(`${email} did not appear in the database`);
}

if (process.env.LANGFUSE_SYNC_USER_PASSWORD === 'run') {
  main().then(() => process.exit(0), (error) => {
    console.error(error.message);
    process.exit(1);
  });
} else {
  module.exports = { syncPassword };
}
