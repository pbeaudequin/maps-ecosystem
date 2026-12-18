# Data attribution and restrictions

Source code is separate from runtime map datasets. Do not copy production archives, API responses, user activity or provider keys into this repository.

| Asset or provider | Provenance / status |
| --- | --- |
| AINEVA regions and avalanche bulletins | [AINEVA open data](https://bollettini.aineva.it/more/open-data), CC BY 4.0; retain attribution to producing administrations. |
| French regional boundaries | Provenance manifests in `tiles/boundaries/`, Licence Ouverte 2.0. |
| Austrian, Spanish and Italian boundaries | Provenance manifests in `tiles/boundaries/`, CC BY 4.0. |
| Swiss boundary | © swisstopo; [OGD terms](https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices) allow broad use; the provenance records the Swiss boundary layer. |
| Derived borders and maritime mask | Source manifests in `tiles/boundaries/`; Natural Earth neighbor data is public domain. |
| French snow massifs | CNRM Snowtools massif boundaries; original documentation cites CeCILL-C. Verify exact upstream revision and include required notices. |
| Chamonix peaks | OpenStreetMap contributors, ODbL; see `solar/data/README.md` for query and attribution. |
| Sorbetto | [Provider site](https://tartamillo.wordpress.com/sorbetto/); app attribution references CC BY-NC-SA 4.0 IT. Do not import real archives into a paid engagement without checking the applicable terms. |
| Skitourenguru | [Route terms](https://github.com/skitourenguru/Routes) distinguish regional sources and restrict derived route data to private noncommercial use. Use synthetic fixtures for paid development unless separately permitted. Check ATHM terms independently. |
| GeoNames | CC BY 4.0; downloaded at deployment time. |
| Mapzen, IGN, TINITALY, weather endpoints, ski route sources | Runtime integrations; verify the terms of each dataset/API before enabling live data. |

Vendored browser libraries retain their existing license notices. This inventory records identified provenance and open questions; it is not a comprehensive third-party license clearance.

The eight bundled `maps/static/nivo-*.json` datasets are generated synthetic snow profiles for UI development. They replace the source project's experimental historical observations pending confirmation of their provenance and permitted use. They are unsuitable for snowpack or avalanche assessment.
