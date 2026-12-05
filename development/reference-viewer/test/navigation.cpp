#include "navigation.hpp"
#include <stdexcept>
using namespace opente3;
void require(bool value){if(!value)throw std::runtime_error("navigation assertion failed");}
int main(){
 Model m;m.recordings={{1,"Example","Episode 1","","TV Series","2026-11-22",30},{2,"Example","Episode 2","","TV Series","2026-11-21",30},{3,"Film","","","Movies","2026-11-20",90}};
 m.key(Key::Select);require(m.screen==Screen::Shows&&m.groups().size()==2);
 m.key(Key::Select);require(m.screen==Screen::Group&&m.episodes().size()==2);
 m.key(Key::Down);m.key(Key::Select);require(m.selected==1&&m.screen==Screen::Detail);
 m.key(Key::Clear);require(m.recordings[1].deleted&&m.episodes().size()==1);
 m.key(Key::Back);m.key(Key::Left);require(m.focus==0);
 m.category=9;m.clamp();require(m.visible().size()==1);m.key(Key::Right);m.key(Key::Select);m.key(Key::Clear);require(!m.recordings[1].deleted&&m.episodes().empty());
 m.key(Key::Home);require(m.screen==Screen::Central);
 m.key(Key::Select);m.category=4;m.row=100;m.clamp();require(m.row==0&&m.visible().size()==1);
 m.focus=0;m.key(Key::Options);m.key(Key::Select);require(m.byName);m.key(Key::Down);m.key(Key::Select);require(!m.showCategories&&m.focus==1);m.key(Key::Back);require(!m.options);
 m.key(Key::Guide);for(int i=0;i<100;++i)m.key(Key::Down);require(m.channel==7);m.key(Key::Right);require(m.timeslot==1);m.key(Key::Back);require(m.screen==Screen::Central);
}
