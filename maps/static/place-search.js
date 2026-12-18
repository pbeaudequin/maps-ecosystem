'use strict';

const searchPanel=$('place-search'),searchInput=$('place-query'),searchList=$('search-results');
let searchTimer,searchRequest,searchVersion=0,searchResults=[],searchActive=-1,searchMarker;
const weatherSearch = document.body.classList.contains('weather-page');
const searchToggle = $('search-toggle');
if(weatherSearch) {
  searchPanel.hidden=false;
  $('search-close').setAttribute('aria-label','Réinitialiser la recherche');
  $('search-status').textContent='';
}
function clearSearchWork() {
  clearTimeout(searchTimer);searchRequest?.abort();searchVersion++;
  searchInput.removeAttribute('aria-busy');
}
function clearSearchResults() {
  searchResults=[];searchActive=-1;searchList.replaceChildren();searchList.hidden=true;
  searchInput.setAttribute('aria-expanded','false');searchInput.removeAttribute('aria-activedescendant');
}
function closePlaceSearch() {
  clearSearchWork();clearSearchResults();
  if(weatherSearch) {
    $('search-status').textContent='';
    $('search-retry').hidden=true;
    searchInput.value=weatherPlace.name;
  } else {
    searchPanel.hidden=true;
    searchToggle.setAttribute('aria-expanded','false');
  }
}
function selectSearchResult(index) {
  const result=searchResults[index];if(!result)return;
  closePlaceSearch();searchInput.value=result.name;
  if(weatherSearch) {
    selectWeatherPlace(result);
    searchInput.focus();
    return;
  }
  if(searchMarker)map.removeLayer(searchMarker);
  const label=document.createElement('span');label.textContent=result.name;
  searchMarker=L.circleMarker([result.lat,result.lon],{radius:8,color:'#fff',weight:3,fillColor:'#18251f',fillOpacity:1,interactive:false})
    .addTo(map).bindTooltip(label,{permanent:true,direction:'top',className:'search-place-label',offset:[0,-10]});
  const navigation = new CustomEvent('maps:place-selected', {
    cancelable:true, detail:{lat:result.lat,lon:result.lon,zoom:14}
  });
  if (document.dispatchEvent(navigation)) map.setView([result.lat,result.lon],14);
  $('search-toggle').focus();
}
function activateSearchResult(index) {
  searchActive=index;
  [...searchList.children].forEach((item,i)=>item.setAttribute('aria-selected',String(i===index)));
  if(index>=0){searchInput.setAttribute('aria-activedescendant',`place-result-${index}`);searchList.children[index].scrollIntoView({block:'nearest'});}
}
function schedulePlaceSearch(delay=350) {
  clearSearchWork();clearSearchResults();$('search-retry').hidden=true;
  const query=searchInput.value.trim();
  if(query.length<3){$('search-status').textContent='Saisissez au moins 3 caractères.';return;}
  const version=searchVersion,centre=weatherSearch ? {lat:weatherPlace.lat,lng:weatherPlace.lon} : map.getCenter();
  $('search-status').textContent='Recherche…';searchInput.setAttribute('aria-busy','true');
  searchTimer=setTimeout(async()=>{
    searchRequest=new AbortController();
    try {
      const params=new URLSearchParams({q:query,lat:centre.lat.toFixed(3),lon:centre.lng.toFixed(3)});
      const response=await fetch(`/search?${params}`,{signal:searchRequest.signal,headers:{'Accept':'application/json'}});
      if(response.status===401)location.reload();
      if(!response.ok)throw Error('Recherche indisponible');
      const data=await response.json();
      if(!Array.isArray(data.results))throw Error('Réponse invalide');
      if(version!==searchVersion||searchPanel.hidden)return;
      searchResults=data.results.filter(r=>r&&typeof r.name==='string'&&typeof r.detail==='string'&&Number.isFinite(r.lat)&&Math.abs(r.lat)<=90&&Number.isFinite(r.lon)&&Math.abs(r.lon)<=180).slice(0,6);
      searchResults.forEach((result,index)=>{
        const item=document.createElement('li');item.id=`place-result-${index}`;item.className='search-result';item.setAttribute('role','option');item.setAttribute('aria-selected','false');
        const name=document.createElement('strong');name.textContent=result.name;
        const detail=document.createElement('small');detail.textContent=result.detail;item.append(name,detail);
        item.onpointerdown=event=>event.preventDefault();item.onclick=()=>selectSearchResult(index);
        searchList.append(item);
      });
      searchList.hidden=!searchResults.length;searchInput.setAttribute('aria-expanded',String(!!searchResults.length));
      $('search-status').textContent=searchResults.length?`${searchResults.length} lieux proposés`:'Aucun lieu trouvé.';
    } catch(error) {
      if(error.name==='AbortError'||version!==searchVersion||searchPanel.hidden)return;
      $('search-status').textContent='Recherche indisponible. Réessayez.';$('search-retry').hidden=false;
    } finally {if(version===searchVersion)searchInput.removeAttribute('aria-busy');}
  },delay);
}
function openPlaceSearch() {
  closeTools();searchPanel.hidden=false;$('search-toggle').setAttribute('aria-expanded','true');
  searchInput.focus();searchInput.select();schedulePlaceSearch();
}
if(searchToggle)searchToggle.onclick=()=>{
  if(!searchPanel.hidden)closePlaceSearch();else openPlaceSearch();
};
$('search-close').onclick=()=>{closePlaceSearch();(searchToggle || searchInput).focus();};
$('search-retry').onclick=()=>schedulePlaceSearch(0);
$('menu-toggle')?.addEventListener('click',closePlaceSearch);
searchInput.addEventListener('input',event=>{if(!event.isComposing)schedulePlaceSearch();});
searchInput.addEventListener('compositionstart',()=>{clearSearchWork();clearSearchResults();});
searchInput.addEventListener('compositionend',()=>schedulePlaceSearch());
searchInput.addEventListener('keydown',event=>{
  if(event.isComposing)return;
  if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closePlaceSearch();(searchToggle || searchInput).focus();}
  else if(searchResults.length&&['ArrowDown','ArrowUp'].includes(event.key)) {
    event.preventDefault();activateSearchResult((searchActive+(event.key==='ArrowDown'?1:searchActive<0?0:-1)+searchResults.length)%searchResults.length);
  } else if(event.key==='Enter') {event.preventDefault();if(searchResults.length)selectSearchResult(Math.max(0,searchActive));else schedulePlaceSearch(0);}
});
document.addEventListener('pointerdown',event=>{if(!searchPanel.hidden&&(!weatherSearch||!searchList.hidden)&&!searchPanel.contains(event.target)&&!searchToggle?.contains(event.target))closePlaceSearch();});
document.addEventListener('keydown',event=>{
  if(event.key!=='/'||event.repeat||event.isComposing||event.ctrlKey||event.metaKey||event.altKey)return;
  if(event.target.isContentEditable||event.target.closest?.('input, textarea, select'))return;
  event.preventDefault();if(weatherSearch){searchInput.focus();searchInput.select();}else openPlaceSearch();
});
