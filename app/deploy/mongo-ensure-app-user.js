// Run by the `mongo-init` service: make sure the API's database account
// exists with exactly the access it needs.  Credentials come from the
// environment, never from the command line.

const env = process.env;
for (const name of ["MONGO_ROOT_USERNAME", "MONGO_ROOT_PASSWORD", "MONGO_APP_USERNAME", "MONGO_APP_PASSWORD", "MONGO_DB"]) {
  if (!env[name]) {
    print(`mongo-init: ${name} is not set`);
    quit(1);
  }
}

const connection = new Mongo("mongodb://mongodb:27017");
const admin = connection.getDB("admin");
admin.auth(env.MONGO_ROOT_USERNAME, env.MONGO_ROOT_PASSWORD);

const appDb = connection.getDB(env.MONGO_DB);
const roles = [{ role: "readWrite", db: env.MONGO_DB }];
if (appDb.getUser(env.MONGO_APP_USERNAME)) {
  appDb.updateUser(env.MONGO_APP_USERNAME, { pwd: env.MONGO_APP_PASSWORD, roles });
  print(`mongo-init: updated account '${env.MONGO_APP_USERNAME}' on '${env.MONGO_DB}'`);
} else {
  appDb.createUser({ user: env.MONGO_APP_USERNAME, pwd: env.MONGO_APP_PASSWORD, roles });
  print(`mongo-init: created account '${env.MONGO_APP_USERNAME}' on '${env.MONGO_DB}'`);
}
