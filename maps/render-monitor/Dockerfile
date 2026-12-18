FROM mcr.microsoft.com/playwright:v1.66.0-noble@sha256:34fd38488e4367bb217f88795119f8f07eb2822ee8684d7f24d3430945319bbe
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY monitor.mjs report-support.mjs ./
USER 1000:1000
EXPOSE 8080
CMD ["node", "monitor.mjs"]
