# syntax=docker/dockerfile:1
# Student-code sandbox image for Kotlin submissions (ADR 0104).
#
# Same isolation contract as sandbox.python.Dockerfile / sandbox.java.Dockerfile:
# launched only with --runtime=runsc, --network none for execution / the
# internal package network for Maven resolution, an unprivileged user, a
# read-only root filesystem, and cgroup/tmpfs resource bounds — all
# enforced by the runner service.
#
# Contents: Eclipse Temurin JDK (java/javac for the JVM helper and
# kotlinc's runtime), Apache Maven for groupId:artifactId:version
# dependency resolution, the pinned Kotlin compiler distribution under
# /opt/kotlinc (kotlinc + kotlin-stdlib jars), python3 solely to run the
# trusted cornmark_runner.kotlin_harness control plane (student code
# never executes under it), the harness Java helper compiled to
# /opt/cornmark-harness, the JUnit Platform Console Standalone jar at
# /opt/cornmark-kotlin/junit-standalone.jar (baked so unit_test kinds
# need no per-run install), and the cornmark_runner package under
# /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.kotlin.Dockerfile \
#     -t cornmark-runner-sandbox:kotlin2.4.21 .
# Note: no MAVEN_OPTS here — the runner's resolve scripts set
# -Dmaven.repo.local=/work/m2 themselves; a baked value would redirect
# this build-time fetch into the bind-mounted /work scratch dir.
# JAVA_VERSION is the Temurin JDK feature release kotlinc/java run on —
# an image build arg, not part of the Kotlin runtime_version tag.
# KOTLIN_VERSION must match CORNMARK_CODE_PROJECT_KOTLIN_VERSION, and
# KOTLIN_SHA256 must be updated with it. JUNIT_VERSION is the baked
# test-framework pin; bumping it requires a sandbox image rebuild since
# env-image tags hash the base image ID.

ARG JAVA_VERSION=25
FROM eclipse-temurin:${JAVA_VERSION}-jdk

# Maven (binary tarball — the distro package would drag in a second
# JDK), python3 for the harness control plane, curl for the Kotlin and
# JUnit fetches below.
ARG MAVEN_VERSION=3.9.11
# python3 -m zipfile/tarfile instead of tar/unzip: archive tools can hit
# ENOSYS under amd64 emulation on Apple Silicon (Rosetta/QEMU), which is
# how SANDBOX_PLATFORM builds run.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl python3 \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://archive.apache.org/dist/maven/maven-3/${MAVEN_VERSION}/binaries/apache-maven-${MAVEN_VERSION}-bin.tar.gz" -o /tmp/maven.tgz \
    && python3 -m tarfile -e /tmp/maven.tgz /opt \
    && mv "/opt/apache-maven-${MAVEN_VERSION}" /opt/maven \
    && rm /tmp/maven.tgz
ENV PATH="/opt/maven/bin:${PATH}"

# Kotlin compiler distribution (kotlinc + kotlin-stdlib jars). Pinned by
# version and sha256; the runner's classpath constants in
# cornmark_runner/languages/kotlin.py name /opt/kotlinc paths exactly.
ARG KOTLIN_VERSION=2.4.21
ARG KOTLIN_SHA256=7cc140e76daf416a0424a5557f99afd7ca89ebd463ea1101261e3e01c33e75cd
RUN curl -fsSL "https://github.com/JetBrains/kotlin/releases/download/v${KOTLIN_VERSION}/kotlin-compiler-${KOTLIN_VERSION}.zip" -o /tmp/kotlin.zip \
    && echo "${KOTLIN_SHA256}  /tmp/kotlin.zip" | sha256sum -c - \
    && python3 -m zipfile -e /tmp/kotlin.zip /opt \
    && chmod +x /opt/kotlinc/bin/* \
    && rm /tmp/kotlin.zip
ENV PATH="/opt/kotlinc/bin:${PATH}"

# JUnit Platform Console Standalone — self-contained jar used both to
# compile/run unit_test kinds and (via its classpath presence) to give
# kotlinc the JUnit API. Pinned; the runner's classpath constant in
# cornmark_runner/languages/kotlin.py names this exact path.
ARG JUNIT_VERSION=6.1.2
RUN mkdir -p /opt/cornmark-kotlin \
    && mvn -q -B org.apache.maven.plugins:maven-dependency-plugin:3.8.1:get \
       -Dartifact="org.junit.platform:junit-platform-console-standalone:${JUNIT_VERSION}" \
    && cp "/root/.m2/repository/org/junit/platform/junit-platform-console-standalone/${JUNIT_VERSION}/junit-platform-console-standalone-${JUNIT_VERSION}.jar" \
       /opt/cornmark-kotlin/junit-standalone.jar

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Compile the in-sandbox JVM helper (class index + reflective function
# worker). It has no external deps, so plain javac suffices; the same
# helper serves Kotlin because kotlinc emits JVM bytecode.
RUN mkdir -p /opt/cornmark-harness \
    && javac -nowarn -d /opt/cornmark-harness cornmark_runner/javaharness/CornMark.java
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
