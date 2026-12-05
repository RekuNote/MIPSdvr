#pragma once
#include <algorithm>
#include <array>
#include <cctype>
#include <string_view>
#include <string>
#include <vector>
namespace opente3 {
struct GuideChannel {
 int number;
 std::string_view name;
 bool subscribed;
 bool favorite;
};

inline constexpr std::array<GuideChannel, 8> guideChannels{{
 {101, "Northline", true, true},
 {102, "Fieldwork", true, false},
 {103, "The Eight", true, false},
 {104, "Evergreen", true, true},
 {105, "Civic", true, false},
 {106, "Signal", true, true},
 {107, "Arcadia", false, false},
 {108, "Daybreak", false, false},
}};

inline constexpr std::array<std::string_view, 3> guideFilters{"All channels", "My channels", "Favorites"};
inline constexpr int guideSlotsPerDay = 48;
inline constexpr int guideSlotsVisible = 4;

struct GuideProgram {
 int start;
 int slots;
 std::string_view title;
};

inline GuideProgram guideProgram(int channel, int slot) {
 static constexpr std::array<std::string_view, 12> titles{
  "Coastlines", "New Voices", "The Night Sky", "An Autumn Journey",
  "The Garden", "Little Explorers", "World News", "Under the Surface",
  "Sound and City", "Weekend Sport", "After Dark", "The Long Way Home",
 };
 // A three-slot block contains one hour-long program and one half-hour program.
 const int block = slot / 3;
 const int second = slot % 3 == 2;
 return {block * 3 + 2 * second, second ? 1 : 2, titles[(channel + block * 2 + second) % titles.size()]};
}

inline std::string guideTime(int slot) {
 const int hour = (slot / 2) % 24;
 return std::to_string((hour + 11) % 12 + 1) + (slot % 2 ? ":30 " : ":00 ") + (hour < 12 ? "AM" : "PM");
}

struct Recording { int id; std::string title, episode, description, category, date; int minutes; bool watched=false, deleted=false; };
enum class Screen { Central, Shows, Group, Detail, Guide, Search, Manage, Settings, Apps, ToDo, OnePass };
enum class Key { Up, Down, Left, Right, Select, Back, Home, Guide, Options, Sort, Categories, Clear, PageUp, PageDown };
struct Model {
 Screen screen=Screen::Central,detailReturn=Screen::Group; int central=0, category=0, row=0, focus=1, selected=-1, groupRow=0, channel=0, timeslot=0, submenu=0,guideFilter=0; bool byName=false, showCategories=true, options=false,recordPending=false,guideByName=false; int option=0; std::string folder, notice, search;
 std::vector<std::string> scheduled,onePasses;
 std::vector<std::string> categories={"All","Going Away Soon","Partially Watched","TV Series","Movies","Sports","Kids","Suggestions","Devices","Recently Deleted"};
 std::vector<Recording> recordings;
 std::vector<int> visible() const {
  std::vector<int> out;
  for(int i=0;i<(int)recordings.size();++i) {
   const auto&r=recordings[i]; const auto&c=categories[category];
   if(r.deleted!=(c=="Recently Deleted"))continue;
   if(c=="Going Away Soon"||c=="Suggestions"||c=="Devices")continue;
   if(c!="All"&&c!="Recently Deleted"&&c!="Partially Watched"&&r.category!=c)continue;
   if(c=="Partially Watched"&&!r.watched)continue;
   out.push_back(i);
  }
  std::stable_sort(out.begin(),out.end(),[&](int a,int b){return byName?recordings[a].title<recordings[b].title:recordings[a].date>recordings[b].date;});return out;
 }
 std::vector<std::string> groups() const {std::vector<std::string> out;for(int i:visible())if(std::find(out.begin(),out.end(),recordings[i].title)==out.end())out.push_back(recordings[i].title);return out;}
 std::vector<int> episodes() const {std::vector<int> out;for(int i:visible())if(recordings[i].title==folder)out.push_back(i);return out;}
 std::vector<int> searchResults()const{std::vector<int>out;std::string term=search;std::transform(term.begin(),term.end(),term.begin(),[](unsigned char c){return char(std::tolower(c));});for(int i=0;i<(int)recordings.size();++i){auto name=recordings[i].title;std::transform(name.begin(),name.end(),name.begin(),[](unsigned char c){return char(std::tolower(c));});if(!recordings[i].deleted&&name.find(term)!=std::string::npos)out.push_back(i);}return out;}
 std::vector<int> channelOrder() const {
  std::vector<int> order;
  for (int i = 0; i < static_cast<int>(guideChannels.size()); ++i) {
   const auto& service = guideChannels[i];
   if (guideFilter == 0 || (guideFilter == 1 && service.subscribed) ||
       (guideFilter == 2 && service.favorite)) {
    order.push_back(i);
   }
  }
  if (guideByName) {
   std::sort(order.begin(), order.end(), [](int a, int b) {
    return guideChannels[a].name < guideChannels[b].name;
   });
  }
  return order;
 }

 void changeGuideOrder(bool changeFilter) {
  const auto selectedChannel = channelOrder()[channel];
  if (changeFilter) {
   guideFilter = (guideFilter + 1) % static_cast<int>(guideFilters.size());
  } else {
   guideByName = !guideByName;
  }
  const auto order = channelOrder();
  const auto retained = std::find(order.begin(), order.end(), selectedChannel);
  channel = retained == order.end() ? 0 : static_cast<int>(retained - order.begin());
 }

 void clamp(){auto g=groups();row=std::clamp(row,0,std::max(0,(int)g.size()-1));auto e=episodes();groupRow=std::clamp(groupRow,0,std::max(0,(int)e.size()-1));}
 void key(Key k) {
  if(k==Key::Home){screen=Screen::Central;options=false;recordPending=false;notice.clear();return;}
  if(k==Key::Guide){screen=Screen::Guide;options=false;recordPending=false;notice.clear();return;}
  if (!notice.empty()) {
   if (k == Key::Select || k == Key::Back) {
    if (k == Key::Select && recordPending) {
     const int service = channelOrder()[channel];
     const auto show = guideProgram(service, timeslot);
     const auto entry = guideTime(show.start) + "  " + std::string(guideChannels[service].name) +
                        "  " + std::string(show.title);
     if (std::find(scheduled.begin(), scheduled.end(), entry) == scheduled.end()) {
      scheduled.push_back(entry);
     }
    }
    recordPending = false;
    notice.clear();
   }
   return;
  }
  if(options){
   if(k==Key::Up||k==Key::Down)option=1-option;
   if(k==Key::Back||k==Key::Options){options=false;return;}
   if(k==Key::Select||k==Key::Left||k==Key::Right){if(screen==Screen::Guide){changeGuideOrder(option==0);}else {if(option==0)byName=!byName;else {showCategories=!showCategories;if(!showCategories)focus=1;}clamp();}}
   return;
  }
  if(screen==Screen::Central){
   if(k==Key::Up)central=std::max(0,central-1);if(k==Key::Down)central=std::min(4,central+1);
   if(k==Key::Select||k==Key::Right){submenu=0;switch(central){case 0:screen=Screen::Shows;focus=1;clamp();break;case 1:screen=Screen::Guide;break;case 2:screen=Screen::Apps;break;case 3:screen=Screen::Manage;break;case 4:screen=Screen::Settings;break;}}return;
  }
  if (screen == Screen::Guide) {
   if (k == Key::Back) { screen = Screen::Central; return; }
   if (k == Key::Options) { options = true; option = 0; return; }
   if (k == Key::Sort || k == Key::Categories) {
    changeGuideOrder(k == Key::Categories);
    return;
   }
   if (k == Key::Up) channel = std::max(0, channel - 1);
   if (k == Key::Down) channel = std::min(static_cast<int>(channelOrder().size()) - 1, channel + 1);
   if (k == Key::Left) timeslot = std::max(0, timeslot - 1);
   if (k == Key::Right) timeslot = std::min(guideSlotsPerDay - 1, timeslot + 1);
   if (k == Key::PageUp) timeslot = std::max(0, timeslot - guideSlotsVisible);
   if (k == Key::PageDown) timeslot = std::min(guideSlotsPerDay - 1, timeslot + guideSlotsVisible);
   if (k == Key::Select) {
    const auto program = guideProgram(channelOrder()[channel], timeslot);
    notice = "Add " + std::string(program.title) + " to the local To Do List?";
    recordPending = true;
   }
   return;
  }
  if(screen==Screen::Manage||screen==Screen::Settings||screen==Screen::Apps||screen==Screen::ToDo||screen==Screen::OnePass||screen==Screen::Search){
   if(k==Key::Back){screen=(screen==Screen::Search||screen==Screen::ToDo||screen==Screen::OnePass)?Screen::Manage:Screen::Central;submenu=0;return;}if(k==Key::Up)submenu=std::max(0,submenu-1);if(k==Key::Down)submenu=std::min(screen==Screen::Settings?6:5,submenu+1);
   if(k==Key::Select||k==Key::Right){if(screen==Screen::Manage){screen=submenu==0?Screen::Search:submenu==1?Screen::OnePass:submenu==2?Screen::ToDo:Screen::Shows;if(submenu==5)category=9;submenu=0;row=0;clamp();}else if(screen==Screen::Search){auto results=searchResults();if(!results.empty()){selected=results[std::min(submenu,(int)results.size()-1)];folder=recordings[selected].title;detailReturn=Screen::Search;screen=Screen::Detail;}}else if(screen==Screen::OnePass){auto list=groups();if(!list.empty()){auto name=list[std::min(submenu,(int)list.size()-1)];auto it=std::find(onePasses.begin(),onePasses.end(),name);if(it==onePasses.end())onePasses.push_back(name);else onePasses.erase(it);}}else notice="This device service is not connected.";}return;
  }
  if(k==Key::Back||k==Key::Left){
   if(screen==Screen::Detail){screen=detailReturn;return;}
   if(screen==Screen::Group){screen=Screen::Shows;return;}
   if(k==Key::Left&&showCategories&&focus==1){focus=0;return;}
   screen=Screen::Central;return;
  }
  if(screen==Screen::Shows){
   if(k==Key::Options){options=true;option=0;return;}
   if(k==Key::Sort){byName=!byName;clamp();return;}
   if(k==Key::Categories){showCategories=!showCategories;focus=showCategories?0:1;return;}
   if(k==Key::Right&&focus==0){focus=1;return;}
   int step=k==Key::PageDown?7:k==Key::PageUp?-7:k==Key::Down?1:k==Key::Up?-1:0;
   if(focus==0){category=std::clamp(category+step,0,(int)categories.size()-1);row=0;}
   else {row+=step;clamp();}
   if((k==Key::Select||k==Key::Right)&&focus==1){auto g=groups();if(!g.empty()){folder=g[row];groupRow=0;screen=Screen::Group;}}
   if(k==Key::Select&&focus==0)focus=1;
   return;
  }
  auto e=episodes();
  if(screen==Screen::Group){
   groupRow+=(k==Key::Down?1:k==Key::Up?-1:0);clamp();
   if((k==Key::Select||k==Key::Right)&&!e.empty()){selected=e[groupRow];detailReturn=Screen::Group;screen=Screen::Detail;}
   if(k==Key::Clear&&!e.empty()){recordings[e[groupRow]].deleted=!recordings[e[groupRow]].deleted;clamp();}return;
  }
  if(screen==Screen::Detail&&selected>=0){
   if(k==Key::Clear){recordings[selected].deleted=!recordings[selected].deleted;screen=Screen::Group;clamp();}
   else if(k==Key::Select)notice="No recording source is connected. Playback requires a media backend.";
  }
 }
};
}
