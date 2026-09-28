// Mock MT4 API for execution of the extracted second-entry MQL4 logic.

#include <string>
#include <vector>
#include <map>
#include <cassert>
#include <iostream>
using string=std::string; using datetime=long;
const int OP_BUY=0, OP_SELL=1, MODE_TRADES=0, MODE_HISTORY=1, SELECT_BY_POS=0, SELECT_BY_TICKET=1, clrLime=0, clrRed=1;
int MagicNumber=10, Slippage=5, lastError=0, sends=0, failure=0;
double Bid=94, Ask=95, SecondEntryTriggerPips=5, SpecPipSize=1;
bool reenter=false, testing=false, createFailure=false, createRace=false;
struct Order {int ticket,magic,type; datetime opened,closed; string comment;};
std::vector<Order> orders; Order selected;
std::map<string,double> globals;
int SecondEntryMagicNumber(){return MagicNumber+1;}
string Symbol(){return "XAUUSD";} string OrderSymbol(){return Symbol();}
int OrdersTotal(){int n=0;for(auto o:orders)if(!o.closed)n++;return n;}
int OrdersHistoryTotal(){return orders.size()-OrdersTotal();}
bool OrderSelect(int n,int mode,int pool=0){for(auto o:orders){if(mode==SELECT_BY_TICKET){if(o.ticket==n){selected=o;return true;}}else if((pool==0)==(o.closed==0)){if(n--==0){selected=o;return true;}}}return false;}
int OrderMagicNumber(){return selected.magic;} int OrderType(){return selected.type;}
int OrderTicket(){return selected.ticket;} datetime OrderOpenTime(){return selected.opened;}
datetime OrderCloseTime(){return selected.closed;} string OrderComment(){return selected.comment;}
double OrderOpenPrice(){return 100;} double OrderStopLoss(){return 90;} double OrderTakeProfit(){return 110;}
string AccountServer(){return "test";} int AccountNumber(){return 123;}
string IntegerToString(int v){return std::to_string(v);} bool IsTesting(){return testing;}
int StringFind(string s,string sub){auto p=s.find(sub);return p==string::npos?-1:p;}
int StringLen(string s){return s.size();}
bool GlobalVariableCheck(string s){return globals.count(s);}
double GlobalVariableGet(string s){return globals[s];}
datetime GlobalVariableSet(string s,double v){globals[s]=v;return 1;}
bool GlobalVariableTemp(string s){if(createFailure){lastError=4503;return false;}if(createRace){globals.emplace(s,0);lastError=4502;return false;}if(globals.count(s)){lastError=4502;return false;}globals.emplace(s,0);return true;}
bool GlobalVariableSetOnCondition(string s,double v,double expected){auto it=globals.find(s);if(it==globals.end()||it->second!=expected)return false;it->second=v;return true;}
void GlobalVariablesFlush(){} void RefreshRates(){} void ResetLastError(){lastError=0;}
int GetLastError(){return lastError;} double CalculateLotSize(){return .02;}
template<class... T> void Print(T... args){}
void ManageSecondEntry();
int OrderSend(string,int type,double,double,int,double,double,string comment,int magic,int,int){sends++;if(reenter){reenter=false;ManageSecondEntry();}if(failure){lastError=failure;return -1;}int ticket=100+sends;orders.push_back({ticket,magic,type,20,0,comment});return ticket;}

// INSERT_MQL4_GUARD

void reset(){orders={{1,10,OP_BUY,10,0,"first"}};globals.clear();sends=0;failure=0;testing=false;reenter=false;createFailure=false;createRace=false;testedSecondEntryParent=-1;Bid=94;Ask=95;}
int main(){
reset();Bid=99;ManageSecondEntry();assert(sends==0);Bid=94;ManageSecondEntry();assert(sends==1); // regression: trigger on a later tick with an existing lock
reset();reenter=true;ManageSecondEntry();ManageSecondEntry();assert(sends==1); // overlapping chart and next tick
orders.back().closed=30;ManageSecondEntry();assert(sends==1); // second closed, parent alive
// Recover from history if persistent state is unavailable.
globals.clear();ManageSecondEntry();assert(sends==1);
reset();failure=128;ManageSecondEntry();failure=0;ManageSecondEntry();assert(sends==1); // ambiguous response
reset();failure=138;ManageSecondEntry();failure=0;ManageSecondEntry();assert(sends==2); // definite rejection
reset();orders.push_back({2,11,OP_BUY,20,0,"pb-ema-2nd-entry"});ManageSecondEntry();orders.back().closed=30;ManageSecondEntry();assert(sends==0); // adopt existing legacy second
reset();orders.push_back({2,11,OP_BUY,5,8,"pb-ema-2nd-entry"});ManageSecondEntry();assert(sends==1); // previous cycle history
reset();Bid=99;ManageSecondEntry();assert(sends==0); // threshold
reset();orders[0].type=OP_SELL;Bid=105;Ask=106;ManageSecondEntry();assert(sends==1); // sell
reset();testing=true;ManageSecondEntry();orders.back().closed=30;ManageSecondEntry();assert(sends==1&&globals.empty()); // tester isolation
reset();globals[SecondEntryKey(1)+".lock"]=1;ManageSecondEntry();assert(sends==0); // busy lock
reset();createRace=true;ManageSecondEntry();assert(sends==1); // another chart created lock before us
reset();createFailure=true;ManageSecondEntry();assert(sends==0); // fail closed on real creation errors
std::cout<<"Guard scenarios passed (C++ harness with mocked MT4 API)\n";
}
