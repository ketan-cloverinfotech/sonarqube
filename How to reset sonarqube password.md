# How to reset password
### Step 1: login sonarqube database server,
Docker compose file is as follow,

```
version: "3.9"

services:
  db:
    image: postgres:16
    container_name: sonarqube-db
    restart: unless-stopped
    env_file: .env
    environment:
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: ${POSTGRES_DB}
    volumes:
      - ./volumes/pg_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB} || exit 1"]
      interval: 10s
      timeout: 5s
      retries: 10

  sonarqube:
    image: sonarqube:community # (optionally pin exact tag, e.g. sonarqube:25.1.0-community)
    container_name: sonarqube
    depends_on:
      db:
        condition: service_healthy
    restart: unless-stopped
    env_file: .env
    environment:
      SONAR_JDBC_URL: ${SONAR_JDBC_URL}
      SONAR_JDBC_USERNAME: ${SONAR_JDBC_USERNAME}
      SONAR_JDBC_PASSWORD: ${SONAR_JDBC_PASSWORD}
      SONAR_ES_BOOTSTRAP_CHECKS_DISABLE: true
      # Optional sizing:
      # SONAR_WEB_JAVAOPTS: ${SONAR_WEB_JAVAOPTS:-"-Xms1g -Xmx1g"}
    ports:
      - "9000:9000"
    ulimits:
      nofile:
        soft: 131072
        hard: 131072
      nproc: 8192
    volumes:
      - ./volumes/sonarqube_data:/opt/sonarqube/data
      - ./volumes/sonarqube_extensions:/opt/sonarqube/extensions
      - ./volumes/sonarqube_logs:/opt/sonarqube/logs
```
and .env file is as follow,

.env
```
POSTGRES_USER=sonar
POSTGRES_PASSWORD=sonarqube123
POSTGRES_DB=sonarqube
SONAR_JDBC_URL=jdbc:postgresql://db:5432/sonarqube
SONAR_JDBC_USERNAME=sonar
SONAR_JDBC_PASSWORD=sonarqube123
# Optional:
# SONAR_WEB_JAVAOPTS=-Xms1g -Xmx1g
```

## Suppose you forgot your password
### go inside db server
```
docker compose exec db bash -lc 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```
### reset password 
```
UPDATE users SET
  crypted_password='100000$t2h8AtNs1AlCHuLobDjHQTn9XppwTIx88UjqUm4s8RsfTuXQHSd/fpFexAnewwPsO6jGFQUv/24DnO55hY6Xew==',
  salt='k9x9eN127/3e/hf38iNiKwVfaVk=',
  hash_method='PBKDF2',
  reset_password=true,
  user_local=true,
  active=true
WHERE login='admin';
```
#### restart the sonarqube server
```
docker compose restart sonarqube
```
#### On sonarqube UI at port 9090 use credentials like,
user: admin
password: admin

and reset again
