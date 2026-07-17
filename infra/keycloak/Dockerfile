FROM quay.io/keycloak/keycloak:26.0

# Bake Quarkus augmentation into the local image. This keeps runtime startup
# lightweight on Docker Desktop, where several local projects share memory.
RUN /opt/keycloak/bin/kc.sh build
