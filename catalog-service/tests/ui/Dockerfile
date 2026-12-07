FROM node:24-alpine

WORKDIR /checks
RUN npm install --no-package-lock --ignore-scripts --no-audit --no-fund jsdom@27.4.0
COPY catalog.test.mjs .
USER node
CMD ["node", "--test", "catalog.test.mjs"]
