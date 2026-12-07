FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html
COPY users/ /usr/share/nginx/html/users/
COPY catalog/ /usr/share/nginx/html/catalog/
COPY lending/ /usr/share/nginx/html/lending/
COPY assets/ /usr/share/nginx/html/assets/
EXPOSE 80
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1/_frontend/health | grep -q 'frontend-ok' || exit 1
