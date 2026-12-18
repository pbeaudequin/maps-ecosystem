'use strict';

// Informational map panels share one flow, so changing content cannot overlap.
const mapPanels=document.createElement('div');
mapPanels.id='map-panels';
for(const id of ['map-vigilance','map-bra-teaser','radar-cursor-overlay','profile']){
  const panel=document.getElementById(id);
  if(panel)mapPanels.append(panel);
}
document.body.append(mapPanels);
