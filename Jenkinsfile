pipeline {
    agent {
        kubernetes {
            yaml '''
                apiVersion: v1
                kind: Pod
                spec:
                  activeDeadlineSeconds: 7200
                  serviceAccountName: jenkins-admin
                  imagePullSecrets:
                  - name: dockerhub-credentials
                  containers:
                  - name: python
                    image: docker.io/library/python:3.12
                    command: ["cat"]
                    tty: true
                    resources:
                      requests:
                        cpu: "25m"
                        memory: "512Mi"
                      limits:
                        cpu: "100m"
                        memory: "1024Mi"
                    volumeMounts:
                    - mountPath: /home/jenkins/agent
                      name: workspace-volume
                    workingDir: /home/jenkins/agent
                  - name: docker
                    image: docker.io/library/docker:23-dind
                    # Run Docker daemon (DinD) with settings compatible with K8s nodes
                    args:
                    - "--host=tcp://0.0.0.0:2375"
                    - "--host=unix:///var/run/docker.sock"
                    - "--storage-driver=overlay2"
                    - "--mtu=1440"
                    privileged: true
                    securityContext:
                      privileged: true
                    resources:
                      requests:
                        cpu: "10m"
                        memory: "256Mi"
                      # The image build runs entirely inside this daemon, so a
                      # 50m limit throttled it to 5% of a core (apt alone took
                      # ~20min). Requests stay small so scheduling is unchanged;
                      # only the burst ceiling is raised.
                      limits:
                        cpu: "800m"
                        memory: "2Gi"
                    env:
                    - name: DOCKER_HOST
                      value: tcp://localhost:2375
                    - name: DOCKER_TLS_CERTDIR
                      value: ""
                    - name: DOCKER_BUILDKIT
                      value: "1"
                    - name: DOCKER_DRIVER
                      value: overlay2
                    volumeMounts:
                    - mountPath: /home/jenkins/agent
                      name: workspace-volume
                    - mountPath: /var/lib/docker
                      name: docker-graph-storage
                  - name: kubectl
                    image: docker.io/bitnami/kubectl:latest
                    command: ["/bin/sh"]
                    args: ["-c", "while true; do sleep 30; done"]
                    alwaysPull: true
                    securityContext:
                      runAsUser: 0
                    resources:
                      requests:
                        cpu: "10m"
                        memory: "128Mi"
                      limits:
                        cpu: "50m"
                        memory: "256Mi"
                    volumeMounts:
                    - mountPath: /home/jenkins/agent
                      name: workspace-volume
                  - name: jnlp
                    image: docker.io/jenkins/inbound-agent:3309.v27b_9314fd1a_4-1-jdk21
                    resources:
                      requests:
                        cpu: "25m"
                        memory: "192Mi"
                      limits:
                        cpu: "100m"
                        memory: "512Mi"
                  volumes:
                  - name: workspace-volume
                    emptyDir: {}
                  - name: docker-graph-storage
                    emptyDir: {}
            '''
            defaultContainer 'python'
            inheritFrom 'default'
        }
    }
    options {
        timestamps()
        disableConcurrentBuilds()
    }
    parameters {
        booleanParam(name: 'ENABLE_MACRO_COLLECTION', defaultValue: true,
            description: 'Enable scheduled macro data collection during deployment (requires BLS_API_KEY and FRED_API_KEY Jenkins credentials).')
        booleanParam(name: 'ROLLBACK_DRILL', defaultValue: false,
            description: 'Force the post-deploy smoke test to fail, to prove the automatic rollback puts the previous image back.')
        booleanParam(name: 'DEPLOY_IBKR_GATEWAY', defaultValue: false,
            description: 'Deploy and restart the separate IBKR Gateway only when its code or configuration changed.')
    }
    environment {
        DOCKER_IMAGE = 'docker.io/papakao/maya-sawa'
        DOCKER_TAG = "${BUILD_NUMBER}"
        IBKR_GATEWAY_IMAGE = 'papakao/ibkr-gateway'
        MACRO_ENABLED = "${params.ENABLE_MACRO_COLLECTION}"
    }
    stages {
        stage('Wait for tests') {
            steps {
                container('python') {
                    withCredentials([string(credentialsId: 'GITHUB_TOKEN', variable: 'GITHUB_TOKEN')]) {
                        sh 'python scripts/wait_for_tests.py'
                    }
                }
            }
        }

        stage('Clone and Setup') {
            steps {
                container('python') {
                    script {
                        sh '''
                            # 確認 pyproject.toml 存在
                            ls -la
                            if [ ! -f "pyproject.toml" ]; then
                                echo "Error: pyproject.toml not found!"
                                exit 1
                            fi
                        '''
                        withCredentials([
                            string(credentialsId: 'OPENAI_API_KEY', variable: 'OPENAI_API_KEY'),
                            string(credentialsId: 'OPENAI_ORGANIZATION', variable: 'OPENAI_ORGANIZATION'),
                            string(credentialsId: 'DB_HOST', variable: 'DB_HOST'),
                            string(credentialsId: 'DB_PORT', variable: 'DB_PORT'),
                            string(credentialsId: 'DB_DATABASE', variable: 'DB_DATABASE'),
                            string(credentialsId: 'DB_USERNAME', variable: 'DB_USERNAME'),
                            string(credentialsId: 'DB_PASSWORD', variable: 'DB_PASSWORD'),
                            string(credentialsId: 'PEOPLE_DB_HOST', variable: 'PEOPLE_DB_HOST'),
                            string(credentialsId: 'PEOPLE_DB_PORT', variable: 'PEOPLE_DB_PORT'),
                            string(credentialsId: 'PEOPLE_DB_DATABASE', variable: 'PEOPLE_DB_DATABASE'),
                            string(credentialsId: 'PEOPLE_DB_USERNAME', variable: 'PEOPLE_DB_USERNAME'),
                            string(credentialsId: 'PEOPLE_DB_PASSWORD', variable: 'PEOPLE_DB_PASSWORD'),
                            string(credentialsId: 'REDIS_HOST', variable: 'REDIS_HOST'),
                            string(credentialsId: 'REDIS_CUSTOM_PORT', variable: 'REDIS_CUSTOM_PORT'),
                            string(credentialsId: 'REDIS_PASSWORD', variable: 'REDIS_PASSWORD'),
                            string(credentialsId: 'REDIS_QUEUE_MAYA', variable: 'REDIS_QUEUE_MAYA'),
                            string(credentialsId: 'PUBLIC_API_BASE_URL', variable: 'PUBLIC_API_BASE_URL'),
                            string(credentialsId: 'PUBLIC_TYMB_URL', variable: 'PUBLIC_TYMB_URL'),
                            string(credentialsId: 'AI_USAGE_INGEST_TOKEN', variable: 'AI_USAGE_INGEST_TOKEN'),
                            string(credentialsId: 'MONGODB_URI', variable: 'MONGODB_URI'),
                            string(credentialsId: 'KEYCLOAK_AUTH_SERVER_URL', variable: 'KEYCLOAK_AUTH_SERVER_URL'),
                            string(credentialsId: 'PUBLIC_REALM', variable: 'PUBLIC_REALM'),
                            string(credentialsId: 'SHIOAJI_API_KEY', variable: 'SHIOAJI_API_KEY'),
                            string(credentialsId: 'SHIOAJI_SECRET_KEY', variable: 'SHIOAJI_SECRET_KEY')
                        ]) {
                            sh '''
                                # 創建配置目錄
                                mkdir -p config
                                
                                cat > config/env.properties <<EOL
                                # OpenAI Configuration
                                OPENAI_API_KEY=${OPENAI_API_KEY}
                                OPENAI_ORGANIZATION=${OPENAI_ORGANIZATION}
                                OPENAI_API_BASE=https://api.openai.com/v1
                                
                                # Main Database Configuration (articles table)
                                DB_HOST=${DB_HOST}
                                DB_PORT=${DB_PORT}
                                DB_DATABASE=${DB_DATABASE}
                                DB_USERNAME=${DB_USERNAME}
                                DB_PASSWORD=${DB_PASSWORD}
                                DB_SSLMODE=require
                                
                                # People Database Configuration (people/weapon tables)
                                PEOPLE_DB_HOST=${PEOPLE_DB_HOST}
                                PEOPLE_DB_PORT=${PEOPLE_DB_PORT}
                                PEOPLE_DB_DATABASE=${PEOPLE_DB_DATABASE}
                                PEOPLE_DB_USERNAME=${PEOPLE_DB_USERNAME}
                                PEOPLE_DB_PASSWORD=${PEOPLE_DB_PASSWORD}
                                PEOPLE_DB_SSLMODE=require
                                
                                # Redis Configuration
                                REDIS_HOST=${REDIS_HOST}
                                REDIS_CUSTOM_PORT=${REDIS_CUSTOM_PORT}
                                REDIS_PASSWORD=${REDIS_PASSWORD}
                                REDIS_QUEUE_MAYA=${REDIS_QUEUE_MAYA}
                                
                                # API Configuration
                                PUBLIC_API_BASE_URL=${PUBLIC_API_BASE_URL}
                                PUBLIC_TYMB_URL=${PUBLIC_TYMB_URL}
                                AI_USAGE_INGEST_TOKEN=${AI_USAGE_INGEST_TOKEN}
                                KEYCLOAK_AUTH_SERVER_URL=${KEYCLOAK_AUTH_SERVER_URL}
                                PUBLIC_REALM=${PUBLIC_REALM}
                                SHIOAJI_API_KEY=${SHIOAJI_API_KEY}
                                SHIOAJI_SECRET_KEY=${SHIOAJI_SECRET_KEY}
                                SHIOAJI_SIMULATION=false
                                SHIOAJI_PORTFOLIO_ENABLED=true
                                SHIOAJI_QUOTE_CACHE_SECONDS=60
                                SHIOAJI_PORTFOLIO_CACHE_SECONDS=3600
                                
                                # Voyeur Configuration (MONGODB_URI includes auth credentials)
                                MONGODB_URI=${MONGODB_URI}
                                MONGODB_DB=voyeur
                                MONGODB_COLLECTION=metrics
                                REDIS_QUEUE_VOYEUR=voyeur_queue
                                WEBSOCKET_HOST=tymultiverse.cc
                                WEBSOCKET_PORT=443
                                WEBSOCKET_PATH=/tymb/metrics
                                
                                # Feature Flags
                                ENABLE_PEOPLE_WEAPONS_SYNC=true
                                ENABLE_AUTO_SYNC_ON_STARTUP=true
                                ENABLE_PEOPLE_WEAPONS_PERIODIC_SYNC=true
                                ENABLE_PERIODIC_SYNC=true
                                EOL
                            '''
                        }
                    }
                }
            }
        }

        stage('Build Docker Image with BuildKit') {
            steps {
                container('docker') {
                    script {
                        withCredentials([usernamePassword(credentialsId: 'dockerhub-credentials', usernameVariable: 'DOCKER_USERNAME', passwordVariable: 'DOCKER_PASSWORD')]) {
                            sh '''
                                cd "${WORKSPACE}"
                                echo "${DOCKER_PASSWORD}" | docker login -u "${DOCKER_USERNAME}" --password-stdin
                                # 確認 Dockerfile 存在
                                ls -la
                                if [ ! -f "Dockerfile" ]; then
                                    echo "Error: Dockerfile not found!"
                                    exit 1
                                fi

                                # 構建 Maya Sawa 鏡像
                                docker build \
                                    --build-arg BUILDKIT_INLINE_CACHE=1 \
                                    --cache-from ${DOCKER_IMAGE}:latest \
                                    -t ${DOCKER_IMAGE}:${DOCKER_TAG} \
                                    -t ${DOCKER_IMAGE}:latest \
                                    .
                            '''

                            // 推送鏡像 (加入重試機制)
                            retry(3) {
                                sleep(10)
                                sh '''
                                    docker push ${DOCKER_IMAGE}:${DOCKER_TAG}
                                    docker push ${DOCKER_IMAGE}:latest
                                '''
                            }
                        }
                    }
                }
            }
        }

        stage('Build & Push IBKR Gateway') {
            when {
                expression { return params.DEPLOY_IBKR_GATEWAY }
            }
            steps {
                container('docker') {
                    script {
                        withCredentials([usernamePassword(credentialsId: 'dockerhub-credentials', usernameVariable: 'DOCKER_USERNAME', passwordVariable: 'DOCKER_PASSWORD')]) {
                            sh '''
                                set -e
                                cd "${WORKSPACE}"
                                echo "${DOCKER_PASSWORD}" | docker login -u "${DOCKER_USERNAME}" --password-stdin
                                # Build context is the ibkr-gateway/ subdir (vendored CPAPI runtime).
                                docker build \
                                    -t ${IBKR_GATEWAY_IMAGE}:latest \
                                    ibkr-gateway
                            '''
                            retry(3) {
                                sleep(10)
                                sh 'docker push ${IBKR_GATEWAY_IMAGE}:latest'
                            }
                        }
                    }
                }
            }
        }

        stage('Debug Environment') {
            steps {
                container('kubectl') {
                    script {
                        echo "=== Listing all environment variables ==="
                        sh 'printenv | sort'
                    }
                }
            }
        }

        stage('Configure Macro Collection') {
            when {
                expression { return params.ENABLE_MACRO_COLLECTION }
            }
            steps {
                container('kubectl') {
                    // The secret already exists in the cluster; a missing credential must not block a deploy.
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'BLS/FRED credential unavailable; kept the existing macro-data-credentials secret') {
                    withCredentials([
                        string(credentialsId: 'BLS_API_KEY', variable: 'BLS_API_KEY'),
                        string(credentialsId: 'FRED_API_KEY', variable: 'FRED_API_KEY')
                    ]) {
                        sh '''
                            set -e
                            printf 'BLS_API_KEY=%s\nFRED_API_KEY=%s\n' "$BLS_API_KEY" "$FRED_API_KEY" | kubectl create secret generic macro-data-credentials \
                              --from-env-file=/dev/stdin \
                              -n default \
                              --dry-run=client -o yaml | kubectl apply -f -
                        '''
                    }
                    }
                }
            }
        }

        stage('Configure Gemini Visibility') {
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'Gemini visibility secret not updated') {
                        withCredentials([string(credentialsId: 'GEMINI_API_KEY', variable: 'GEMINI_API_KEY')]) {
                            sh '''
                                set +x
                                printf 'GEMINI_API_KEY=%s\\n' "$GEMINI_API_KEY" | kubectl create secret generic gemini-visibility \
                                  --from-env-file=/dev/stdin -n default --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure Filings Keys') {
            // Korea OpenDART key for the holdings' financial statements; a missing credential must not block deploys.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'OPENDART_API_KEY credential unavailable; Korea filings stay off') {
                        withCredentials([string(credentialsId: 'OPENDART_API_KEY', variable: 'OPENDART_API_KEY')]) {
                            sh '''
                                set -e
                                printf 'OPENDART_API_KEY=%s
' "$OPENDART_API_KEY" | kubectl create secret generic filings-credentials                                   --from-env-file=/dev/stdin                                   -n default                                   --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure Telegram Notifications') {
            // Owner-only bot for routine updates; a missing credential must not block deploys (notifications just stay off).
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'TELEGRAM credentials unavailable; notifications stay off') {
                        withCredentials([
                            string(credentialsId: 'TELEGRAM_BOT_TOKEN', variable: 'TELEGRAM_BOT_TOKEN'),
                            string(credentialsId: 'TELEGRAM_CHAT_ID', variable: 'TELEGRAM_CHAT_ID')
                        ]) {
                            sh '''
                                set -e
                                printf 'TELEGRAM_BOT_TOKEN=%s
TELEGRAM_CHAT_ID=%s
' "$TELEGRAM_BOT_TOKEN" "$TELEGRAM_CHAT_ID" | kubectl create secret generic telegram-notify                                   --from-env-file=/dev/stdin                                   -n default                                   --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure Social Publishing') {
            // Facebook Page / Instagram / Threads publishing (docs/SOCIAL_PUBLISHING.md). Every credential is optional:
            // a platform without its ids/token is simply skipped, and SOCIAL_PUBLISH_ENABLED=true turns the scheduler on.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'Social publishing secret not updated') {
                        script {
                            sh 'rm -f /tmp/social-publish.env'
                            ['SOCIAL_PUBLISH_ENABLED', 'META_PAGE_ID', 'META_PAGE_ACCESS_TOKEN', 'INSTAGRAM_USER_ID',
                             'THREADS_USER_ID', 'THREADS_ACCESS_TOKEN', 'LINKEDIN_ACCESS_TOKEN', 'LINKEDIN_PERSON_URN',
                             'LINE_CHANNEL_SECRET', 'LINE_CHANNEL_ACCESS_TOKEN', 'RUN_FILM_DISPATCH_TOKEN'].each { key ->
                                try {
                                    withCredentials([string(credentialsId: key, variable: 'SOCIAL_VALUE')]) {
                                        sh "printf '%s=%s\\n' '${key}' \"\$SOCIAL_VALUE\" >> /tmp/social-publish.env"
                                    }
                                } catch (err) {
                                    echo "Social credential ${key} not configured; skipping"
                                }
                            }
                            sh '''
                                set -e
                                if [ -s /tmp/social-publish.env ]; then
                                    kubectl create secret generic social-publish --from-env-file=/tmp/social-publish.env \
                                        -n default --dry-run=client -o yaml | kubectl apply -f -
                                fi
                                rm -f /tmp/social-publish.env
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure J-Quants Key') {
            // JPX J-Quants key for the Japan holdings' financial history; a missing credential must not block deploys.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'JQUANTS_API_KEY credential unavailable; Japan history stays off') {
                        withCredentials([string(credentialsId: 'JQUANTS_API_KEY', variable: 'JQUANTS_API_KEY')]) {
                            sh '''
                                set -e
                                printf 'JQUANTS_API_KEY=%s
' "$JQUANTS_API_KEY" | kubectl create secret generic jquants-credentials                                   --from-env-file=/dev/stdin                                   -n default                                   --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure Binance Key') {
            // Read-only Binance key (Enable Reading only) for crypto balances; a missing credential must not block deploys.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'BINANCE_API_KEY/BINANCE_API_SECRET unavailable; crypto balances stay off') {
                        withCredentials([string(credentialsId: 'BINANCE_API_KEY', variable: 'BINANCE_API_KEY'),
                                         string(credentialsId: 'BINANCE_API_SECRET', variable: 'BINANCE_API_SECRET')]) {
                            sh '''
                                set -e
                                printf 'BINANCE_API_KEY=%s\nBINANCE_API_SECRET=%s\n' "$BINANCE_API_KEY" "$BINANCE_API_SECRET" | kubectl create secret generic binance-credentials \
                                  --from-env-file=/dev/stdin -n default --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure EDINET Key') {
            // Free EDINET API v2 key (Japan FSA filings: annual and semiannual securities reports). Owner-registered
            // Jenkins Secret text EDINET_API_KEY; a missing credential must not block deploys.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'EDINET_API_KEY unavailable; EDINET collection stays off') {
                        withCredentials([string(credentialsId: 'EDINET_API_KEY', variable: 'EDINET_API_KEY')]) {
                            sh '''
                                set -e
                                printf 'EDINET_API_KEY=%s\n' "$EDINET_API_KEY" | kubectl create secret generic edinet-credentials \
                                  --from-env-file=/dev/stdin -n default --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Configure Azure Speech Key') {
            // The secret is required by the deployment, but this does not enable automatic synthesis.
            steps {
                container('kubectl') {
                    withCredentials([string(credentialsId: 'AZURE_SPEECH_KEY', variable: 'AZURE_SPEECH_KEY')]) {
                        sh '''
                            set +x
                            set -e
                            printf 'AZURE_SPEECH_KEY=%s\n' "$AZURE_SPEECH_KEY" | kubectl create secret generic azure-speech-credentials --from-env-file=/dev/stdin -n default --dry-run=client -o yaml | kubectl apply -f -
                        '''
                    }
                }
            }
        }

        stage('Configure Brief Mail') {
            // SMTP for the daily reading by email; until these credentials exist, sign-ups are stored and nothing is sent.
            steps {
                container('kubectl') {
                    catchError(buildResult: 'SUCCESS', stageResult: 'UNSTABLE', message: 'Brief mail credentials unavailable; subscription mail stays off') {
                        withCredentials([
                            string(credentialsId: 'BRIEF_MAIL_SMTP_HOST', variable: 'BRIEF_MAIL_SMTP_HOST'),
                            string(credentialsId: 'BRIEF_MAIL_SMTP_USERNAME', variable: 'BRIEF_MAIL_SMTP_USERNAME'),
                            string(credentialsId: 'BRIEF_MAIL_SMTP_PASSWORD', variable: 'BRIEF_MAIL_SMTP_PASSWORD'),
                            string(credentialsId: 'BRIEF_MAIL_FROM', variable: 'BRIEF_MAIL_FROM')
                        ]) {
                            sh '''
                                set +x
                                set -e
                                printf 'BRIEF_MAIL_SMTP_HOST=%s\nBRIEF_MAIL_SMTP_USERNAME=%s\nBRIEF_MAIL_SMTP_PASSWORD=%s\nBRIEF_MAIL_FROM=%s\n' "$BRIEF_MAIL_SMTP_HOST" "$BRIEF_MAIL_SMTP_USERNAME" "$BRIEF_MAIL_SMTP_PASSWORD" "$BRIEF_MAIL_FROM" | kubectl create secret generic brief-mail-credentials --from-env-file=/dev/stdin -n default --dry-run=client -o yaml | kubectl apply -f -
                            '''
                        }
                    }
                }
            }
        }

        stage('Deploy to Kubernetes') {
            steps {
                container('kubectl') {
                    withCredentials([
                        string(credentialsId: 'OPENAI_API_KEY', variable: 'OPENAI_API_KEY'),
                        string(credentialsId: 'OPENAI_ORGANIZATION', variable: 'OPENAI_ORGANIZATION'),
                        string(credentialsId: 'DB_HOST', variable: 'DB_HOST'),
                        string(credentialsId: 'DB_PORT', variable: 'DB_PORT'),
                        string(credentialsId: 'DB_DATABASE', variable: 'DB_DATABASE'),
                        string(credentialsId: 'DB_USERNAME', variable: 'DB_USERNAME'),
                        string(credentialsId: 'DB_PASSWORD', variable: 'DB_PASSWORD'),
                        string(credentialsId: 'PEOPLE_DB_HOST', variable: 'PEOPLE_DB_HOST'),
                        string(credentialsId: 'PEOPLE_DB_PORT', variable: 'PEOPLE_DB_PORT'),
                        string(credentialsId: 'PEOPLE_DB_DATABASE', variable: 'PEOPLE_DB_DATABASE'),
                        string(credentialsId: 'PEOPLE_DB_USERNAME', variable: 'PEOPLE_DB_USERNAME'),
                        string(credentialsId: 'PEOPLE_DB_PASSWORD', variable: 'PEOPLE_DB_PASSWORD'),
                        string(credentialsId: 'REDIS_HOST', variable: 'REDIS_HOST'),
                        string(credentialsId: 'REDIS_CUSTOM_PORT', variable: 'REDIS_CUSTOM_PORT'),
                        string(credentialsId: 'REDIS_PASSWORD', variable: 'REDIS_PASSWORD'),
                        string(credentialsId: 'REDIS_QUEUE_MAYA', variable: 'REDIS_QUEUE_MAYA'),
                        string(credentialsId: 'PUBLIC_API_BASE_URL', variable: 'PUBLIC_API_BASE_URL'),
                        string(credentialsId: 'PUBLIC_TYMB_URL', variable: 'PUBLIC_TYMB_URL'),
                        string(credentialsId: 'AI_USAGE_INGEST_TOKEN', variable: 'AI_USAGE_INGEST_TOKEN'),
                        string(credentialsId: 'MONGODB_URI', variable: 'MONGODB_URI'),
                        string(credentialsId: 'KEYCLOAK_AUTH_SERVER_URL', variable: 'KEYCLOAK_AUTH_SERVER_URL'),
                        string(credentialsId: 'PUBLIC_REALM', variable: 'PUBLIC_REALM'),
                        string(credentialsId: 'SHIOAJI_API_KEY', variable: 'SHIOAJI_API_KEY'),
                        string(credentialsId: 'SHIOAJI_SECRET_KEY', variable: 'SHIOAJI_SECRET_KEY'),
                        string(credentialsId: 'MARKET_INTERNAL_SECRET', variable: 'MARKET_INTERNAL_SECRET')
                    ]) {
                        withCredentials([usernamePassword(credentialsId: 'dockerhub-credentials', usernameVariable: 'DOCKER_USERNAME', passwordVariable: 'DOCKER_PASSWORD')]) {
                            script {
                                try {
                                    // Each market is optional independently; preserve other stored token keys.
                                    ['MARKET_ROUTINE_TAIWAN_TOKEN', 'MARKET_ROUTINE_US_TOKEN'].each { tokenId ->
                                        try {
                                            withCredentials([string(credentialsId: tokenId, variable: 'ROUTINE_FIRE_TOKEN')]) {
                                                withEnv(["ROUTINE_TOKEN_ID=${tokenId}"]) {
                                                    sh '''
                                                        set +x
                                                        set -e
                                                        kubectl create secret generic market-routine-fire \
                                                          --from-literal="${ROUTINE_TOKEN_ID}=${ROUTINE_FIRE_TOKEN}" \
                                                          -n default --dry-run=client -o yaml | \
                                                          kubectl apply --server-side --force-conflicts \
                                                            --field-manager="market-routine-${ROUTINE_TOKEN_ID}" -f -
                                                    '''
                                                }
                                            }
                                        } catch (err) {
                                            echo "Optional routine token ${tokenId} unavailable; preserving the stored Secret key"
                                        }
                                    }
                                    sh '''
                                        set -e

                                        # Ensure envsubst is available (try Debian then Alpine)
                                        if ! command -v envsubst >/dev/null 2>&1; then
                                          (apt-get update && apt-get install -y --no-install-recommends gettext-base ca-certificates) >/dev/null 2>&1 || true
                                          command -v envsubst >/dev/null 2>&1 || (apk add --no-cache gettext ca-certificates >/dev/null 2>&1 || true)
                                        fi

                                        # In-cluster auth via ServiceAccount (serviceAccountName: jenkins-admin)
                                        kubectl cluster-info

                                        # Ensure Docker Hub imagePullSecret exists in default namespace
                                        kubectl create secret docker-registry dockerhub-credentials \
                                          --docker-server=https://index.docker.io/v1/ \
                                          --docker-username="${DOCKER_USERNAME}" \
                                          --docker-password="${DOCKER_PASSWORD}" \
                                          --docker-email="none" \
                                          -n default \
                                          --dry-run=client -o yaml | kubectl apply -f -

                                        # Ensure Shioaji market-data credentials exist as a namespaced Secret
                                        kubectl create secret generic shioaji-market \
                                          --from-literal=SHIOAJI_API_KEY="${SHIOAJI_API_KEY}" \
                                          --from-literal=SHIOAJI_SECRET_KEY="${SHIOAJI_SECRET_KEY}" \
                                          -n default \
                                          --dry-run=client -o yaml | kubectl apply -f -

                                        if [ -n "${MARKET_INTERNAL_SECRET}" ]; then
                                          kubectl create secret generic market-internal-secret \
                                            --from-literal=MARKET_INTERNAL_SECRET="${MARKET_INTERNAL_SECRET}" \
                                            -n default \
                                            --dry-run=client -o yaml | kubectl apply -f -
                                        else
                                          echo "WARNING: MARKET_INTERNAL_SECRET credential is empty; keeping existing market-internal-secret unchanged"
                                        fi

                                        # Inspect manifest directory
                                        ls -la k8s/

                                        echo "Recreating deployment ..."
                                        echo "=== Effective sensitive env values ==="
                                        echo "DB_HOST=${DB_HOST}"
                                        echo "DB_DATABASE=${DB_DATABASE}"
                                        echo "REDIS_HOST=${REDIS_HOST}:${REDIS_CUSTOM_PORT}"

                                        # Remember the running image so a failed smoke test can put it back.
                                        sh scripts/rollback_previous.sh record maya-sawa maya-sawa default || true

                                        # Force recreate deployment for clean restart
                                        kubectl delete deployment maya-sawa -n default --ignore-not-found
                                        envsubst < k8s/deployment.yaml | kubectl apply -f -
                                        kubectl set image deployment/maya-sawa maya-sawa=${DOCKER_IMAGE}:${DOCKER_TAG} -n default
                                        kubectl rollout status deployment/maya-sawa -n default
                                        
                                        # 部署 CronJob
                                        envsubst < k8s/cronjob.yaml | kubectl apply -f -

                                        # Cluster watcher (Telegram alert when pods or nodes are stuck); the script ships as a ConfigMap
                                        kubectl create configmap cluster-watch-script --from-file=cluster_watch.py=scripts/cluster_watch.py -n default --dry-run=client -o yaml | kubectl apply -f -
                                        kubectl apply -f k8s/cluster-watch.yaml

                                        # Keep unrelated IBKR Gateway stable during Maya-only releases.
                                        if [ "${DEPLOY_IBKR_GATEWAY:-false}" = "true" ]; then
                                          kubectl apply -f ibkr-gateway/k8s/deployment.yaml
                                          kubectl rollout restart deployment/ibkr-gw -n default
                                          kubectl rollout status deployment/ibkr-gw -n default
                                        else
                                          echo "Skipping IBKR Gateway deployment; DEPLOY_IBKR_GATEWAY is false"
                                        fi
                                    '''

                                    // 檢查部署狀態
                                    sh 'kubectl get deployments -n default'
                                    sh 'kubectl rollout status deployment/maya-sawa -n default'
                                } catch (Exception e) {
                                    echo "Error during deployment: ${e.message}"
                                    // Debug non-ready pods and recent events
                                    sh '''
                                        set +e
                                        echo "=== Debug: pods for maya-sawa ==="
                                        kubectl get pods -n default -l app.kubernetes.io/name=maya-sawa -o wide || true

                                        echo "=== Debug: describe non-ready pods ==="
                                        for p in $(kubectl get pods -n default -l app.kubernetes.io/name=maya-sawa -o jsonpath='{.items[?(@.status.conditions[?(@.type=="Ready")].status!="True")].metadata.name}'); do
                                          echo "--- $p"
                                          kubectl describe pod -n default "$p" || true
                                          echo "=== Last 200 logs for $p ==="
                                          kubectl logs -n default "$p" --tail=200 || true
                                        done

                                        echo "=== Recent events (default ns) ==="
                                        kubectl get events -n default --sort-by=.lastTimestamp | tail -n 100 || true
                                    '''
                                    throw e
                                }
                            } // end script
                        } // end inner withCredentials
                    } // end outer withCredentials
                } // end container
            } // end steps
        } // end stage

        stage('Smoke test production') {
            steps {
                container('python') {
                    sh "python scripts/smoke.py --scope deploy ${params.ROLLBACK_DRILL ? '--force-fail' : ''}"
                }
            }
            post {
                failure {
                    // The new version is live but broken: put the previous image back. The build stays red.
                    container('kubectl') {
                        sh 'sh scripts/rollback_previous.sh restore maya-sawa maya-sawa default'
                    }
                }
            }
        }
    }

    post {
        always {
            script {
                if (env.WORKSPACE) {
                    cleanWs()
                }
            }
        }
    }
}
