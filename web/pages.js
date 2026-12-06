// Page registry: one module per page.
import { alerts } from './alerts.js';
import { apps } from './apps.js';
import { databases } from './databases.js';
import { handbook } from './handbook.js';
import { host } from './host.js';
import { logs } from './logs.js';
import { network } from './network.js';
import { overview } from './overview.js';
import { continuePage, handovers, projects } from './projects.js';
import { services } from './services.js';

export const pages = {
  overview,
  services,
  databases,
  apps,
  network,
  host,
  logs,
  handbook,
  alerts,
  projects,
  continue: continuePage,
  handovers,
};
